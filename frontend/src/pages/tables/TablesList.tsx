import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { Plus, Table as TableIcon, Trash2, Pencil, Download, Upload, X, Check, Database, ArrowUpRight } from 'lucide-react'
import { metaApi, promotionsApi } from '@/api/promotions'
import * as DropdownMenu from '@radix-ui/react-dropdown-menu'
import { MoreHorizontal, type LucideIcon } from 'lucide-react'
import { ReplicaBadge } from '@/components/sharing/ReplicaBadge'
import { RequestPromotionModal } from '@/components/promotions/RequestPromotionModal'
import { useRef, useState } from 'react'
import { useForm } from 'react-hook-form'
import { dataModelApi, tablesApi } from '@/api/tables'
import { orgsApi } from '@/api/orgs'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { Badge } from '@/components/ui/badge'
import { useOrgTableAccess } from '@/components/layout/orgTableAccess'
import type { OrgTableAction } from '@/api/tables'
import { cn } from '@/utils/cn'
import {
  DataModelChip, ExportDataModelModal, ImportDataModelModal, PublishDataModelModal,
} from './DataModelModals'
import type { Table } from '@/types'

export function TablesList() {
  const { orgId } = useParams<{ orgId: string }>()
  // An org screen: tables belong to the org, and each action runs as the app
  // whose role grants it (resolved by OrgTablesWrapper).
  const access = useOrgTableAccess()
  const can = (_resource: 'table', action: OrgTableAction) => access?.can[action] === true
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [tableToDelete, setTableToDelete] = useState<Table | null>(null)
  const [tableToRename, setTableToRename] = useState<Table | null>(null)
  const [selectMode, setSelectMode] = useState(false)
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const [transferMsg, setTransferMsg] = useState<string | null>(null)
  // The org's data model, moved and versioned on its own — see DataModelModals.
  const [showPublishModel, setShowPublishModel] = useState(false)
  const [showExportModel, setShowExportModel] = useState(false)
  // Promote the data model alone to the next environment (when there is one).
  const [showPromoteModel, setShowPromoteModel] = useState(false)
  const { data: promoTargets } = useQuery({
    queryKey: ['promotions', 'targets'],
    queryFn: () => promotionsApi.targets(),
    staleTime: 60_000,
  })
  const canPromote = (promoTargets?.targets.length ?? 0) > 0
  // Where versions arrive only by promotion, hand-publishing and model imports are off.
  const { data: meta } = useQuery({ queryKey: ['meta'], queryFn: metaApi.get, staleTime: Infinity })
  const promotionOnly = !!meta?.publish_via_promotion_only
  const [modelFile, setModelFile] = useState<File | null>(null)
  const importInputRef = useRef<HTMLInputElement>(null)
  const modelInputRef = useRef<HTMLInputElement>(null)
  const { register, handleSubmit, reset } = useForm<{ name: string; description: string }>()
  const { register: registerRename, handleSubmit: handleRenameSubmit, reset: resetRename } = useForm<{ name: string }>()

  // Every table in the org. Keyed under ['tables', orgId] like the app lists,
  // so the prefix invalidations below refresh this one too.
  const { data: tables = [] } = useQuery({
    queryKey: ['tables', orgId, 'org'],
    queryFn: () => tablesApi.listOrg(orgId!),
    enabled: !!orgId,
  })

  // Version, fingerprints and drift. Org-scoped: one number for the whole
  // organization's schema, shared by every app in it.
  const { data: modelStatus } = useQuery({
    queryKey: ['data-model', orgId],
    queryFn: () => dataModelApi.status(orgId!),
    enabled: !!orgId,
  })

  const { data: org } = useQuery({
    queryKey: ['org', orgId],
    queryFn: () => orgsApi.get(orgId!),
    enabled: !!orgId,
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) =>
      tablesApi.createOrg(orgId!, data),
    onSuccess: (table) => {
      qc.invalidateQueries({ queryKey: ['tables', orgId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      navigate(`/orgs/${orgId}/tables/${table.id}`)
    },
    onError: (err: any) => {
      const msg = err?.response?.data?.error?.message ?? err?.response?.data?.detail
      setCreateError(msg ?? 'Failed to create table.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (tableId: string) => tablesApi.delete(orgId!, tableId),
    onSuccess: () => {
      // Prefix invalidation: the table is visible from every app in the org,
      // so every app's cached list is now stale.
      qc.invalidateQueries({ queryKey: ['tables', orgId] })
      setTableToDelete(null)
    },
  })

  const renameMutation = useMutation({
    mutationFn: ({ tableId, name }: { tableId: string; name: string }) =>
      tablesApi.update(orgId!, tableId, { name }),
    onSuccess: () => {
      // Prefix invalidation: the table is visible from every app in the org,
      // so every app's cached list is now stale.
      qc.invalidateQueries({ queryKey: ['tables', orgId] })
      setTableToRename(null)
      resetRename()
    },
  })

  const exportMutation = useMutation({
    mutationFn: (tableIds: string[]) => tablesApi.exportTables(access!.apps.export!, tableIds),
    onSuccess: () => {
      setSelectMode(false)
      setSelectedIds(new Set())
    },
    onError: (err: any) => setTransferMsg(err?.response?.data?.detail ?? 'Export failed.'),
  })

  const importMutation = useMutation({
    mutationFn: (file: File) => tablesApi.importTables(access!.apps.create!, file),
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['tables', orgId] })
      const n = res.tables?.length ?? 0
      const rows = res.tables?.reduce((s, t) => s + (t.records ?? 0), 0) ?? 0
      setTransferMsg(`Imported ${n} table${n === 1 ? '' : 's'} (${rows} records).`)
    },
    onError: (err: any) => setTransferMsg(err?.response?.data?.detail ?? 'Import failed.'),
  })

  const toggleSelected = (id: string) =>
    setSelectedIds((prev) => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })

  return (
    <div>
      <PageHeader
        title="Tables"
        description="Data tables in this organization — every app here can use them"
        actions={
          <div className="flex items-center gap-2">
            {!selectMode && tables.length > 0 && <DataModelChip status={modelStatus} />}
            {selectMode ? (
              <>
                <Button
                  size="sm"
                  isLoading={exportMutation.isPending}
                  disabled={selectedIds.size === 0}
                  onClick={() => exportMutation.mutate([...selectedIds])}
                >
                  <Download className="h-4 w-4" />
                  Export ({selectedIds.size})
                </Button>
                <Button size="sm" variant="outline" onClick={() => { setSelectMode(false); setSelectedIds(new Set()) }}>
                  <X className="h-4 w-4" />
                  Cancel
                </Button>
              </>
            ) : (
              <>
                {canPromote && tables.length > 0 && (
                  <Button size="sm" variant="outline" onClick={() => setShowPromoteModel(true)}
                    title={`Send the data model to ${promoTargets!.targets.join(' / ')} for approval`}>
                    <ArrowUpRight className="h-4 w-4" />
                    Promote
                  </Button>
                )}
                <MoreMenu items={[
                  { label: 'Export data model', icon: Download, show: tables.length > 0,
                    onClick: () => { setTransferMsg(null); setShowExportModel(true) } },
                  { label: 'Import data model', icon: Upload, show: can('table', 'create') && !promotionOnly,
                    onClick: () => modelInputRef.current?.click() },
                  { label: 'Export tables', icon: Download, show: tables.length > 0 && can('table', 'export'),
                    onClick: () => { setSelectMode(true); setTransferMsg(null) } },
                  { label: 'Import tables', icon: Upload, show: can('table', 'create'),
                    onClick: () => importInputRef.current?.click() },
                  { label: 'Publish data model version', icon: Database, show: tables.length > 0 && !promotionOnly,
                    onClick: () => setShowPublishModel(true) },
                ]} />
                <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('table', 'create')}>
                  <Plus className="h-4 w-4" />
                  New Table
                </Button>
              </>
            )}
          </div>
        }
      />

      <input
        ref={importInputRef}
        type="file"
        accept="application/json,.json"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) { setTransferMsg(null); importMutation.mutate(file) }
          e.target.value = ''
        }}
      />

      <input
        ref={modelInputRef}
        type="file"
        accept="application/zip,.zip"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0]
          if (file) { setTransferMsg(null); setModelFile(file) }
          e.target.value = ''
        }}
      />

      {(transferMsg || importMutation.isPending) && (
        <div className="mb-4 rounded-md border border-border bg-surface px-3 py-2 text-sm text-foreground flex items-center justify-between">
          <span>{importMutation.isPending ? 'Importing tables…' : transferMsg}</span>
          {!importMutation.isPending && (
            <button onClick={() => setTransferMsg(null)} className="text-muted-foreground hover:text-foreground">
              <X className="h-4 w-4" />
            </button>
          )}
        </div>
      )}

      {tables.length === 0 ? (
        <EmptyState
          icon={TableIcon}
          title="No tables yet"
          description="Create a table to start storing data."
          action={{ label: 'Create Table', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {tables.map((t) => {
            const isSelected = selectedIds.has(t.id)
            return (
              <Card
                key={t.id}
                className={cn(
                  'cursor-pointer hover:border-primary/50 transition-colors group relative',
                  selectMode && isSelected && 'border-primary ring-1 ring-primary',
                )}
                onClick={() => {
                  if (selectMode) {
                    toggleSelected(t.id)
                    return
                  }
                  navigate(`/orgs/${orgId}/tables/${t.id}`)
                }}
              >
                {selectMode && (
                  <div className={cn(
                    'absolute top-3 left-3 flex h-4 w-4 items-center justify-center rounded border',
                    isSelected ? 'bg-primary border-primary text-primary-foreground' : 'border-border bg-surface',
                  )}>
                    {isSelected && <Check className="h-3 w-3" />}
                  </div>
                )}
                {!selectMode && (
                  <div className="absolute top-3 right-3 flex items-center gap-1 opacity-0 group-hover:opacity-100 transition-all">
                    {can('table', 'export') && (
                      <button
                        onClick={(e) => { e.stopPropagation(); setTransferMsg(null); exportMutation.mutate([t.id]) }}
                        className="p-1.5 rounded-md text-muted-foreground/40 hover:text-foreground hover:bg-muted transition-colors"
                        title="Export table (schema + records)"
                      >
                        <Download className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {can('table', 'edit') && !t.share_subscription_id && (
                      <button
                        onClick={(e) => { e.stopPropagation(); resetRename({ name: t.name }); setTableToRename(t) }}
                        className="p-1.5 rounded-md text-muted-foreground/40 hover:text-foreground hover:bg-muted transition-colors"
                        title="Rename table"
                      >
                        <Pencil className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {can('table', 'delete') && (
                      <button
                        onClick={(e) => { e.stopPropagation(); setTableToDelete(t) }}
                        className="p-1.5 rounded-md text-muted-foreground/40 hover:text-destructive hover:bg-destructive/10 transition-colors"
                        title="Delete table"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                )}
                <CardHeader>
                  <CardTitle className={cn('text-sm pr-6', selectMode && 'pl-6')}>{t.name}</CardTitle>
                  {t.description && <CardDescription>{t.description}</CardDescription>}
                </CardHeader>
                <CardContent>
                  <div className="flex items-center gap-2 flex-wrap">
                    <Badge variant="secondary">{t.fields.length} fields</Badge>
                    <ReplicaBadge replica={t.replica} compact />
                  </div>
                </CardContent>
              </Card>
            )
          })}
        </div>
      )}

      {/* Create table modal */}
      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Table" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Table Name" placeholder="Customers" required {...register('name')} />
          <Textarea label="Description" placeholder="What data does this table hold?" {...register('description')} />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending}>Create</Button>
          </div>
        </form>
      </Modal>

      {/* Rename table modal */}
      <Modal
        open={!!tableToRename}
        onClose={() => { setTableToRename(null); resetRename() }}
        title="Rename Table"
        size="sm"
      >
        <form
          onSubmit={handleRenameSubmit((d) => tableToRename && renameMutation.mutate({ tableId: tableToRename.id, name: d.name }))}
          className="space-y-4"
        >
          <Input label="Table Name" required {...registerRename('name')} />
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setTableToRename(null); resetRename() }}>
              Cancel
            </Button>
            <Button type="submit" isLoading={renameMutation.isPending}>
              Rename
            </Button>
          </div>
        </form>
      </Modal>

      {/* Delete table confirmation */}
      <Modal
        open={!!tableToDelete}
        onClose={() => setTableToDelete(null)}
        title="Delete Table"
        size="sm"
      >
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Are you sure you want to delete <span className="font-semibold text-foreground">{tableToDelete?.name}</span>?
            This will permanently drop the table and all its records. This action cannot be undone.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setTableToDelete(null)}>Cancel</Button>
            <Button
              variant="destructive"
              isLoading={deleteMutation.isPending}
              onClick={() => tableToDelete && deleteMutation.mutate(tableToDelete.id)}
            >
              Delete Table
            </Button>
          </div>
        </div>
      </Modal>

      {/* The org's data model: published, exported and imported on its own. */}
      <PublishDataModelModal
        orgId={orgId!}
        status={modelStatus}
        open={showPublishModel}
        onClose={() => setShowPublishModel(false)}
        onPublished={() => {
          qc.invalidateQueries({ queryKey: ['data-model', orgId] })
          setTransferMsg('Data model published.')
        }}
      />

      {canPromote && showPromoteModel && (
        <RequestPromotionModal
          open
          onClose={() => setShowPromoteModel(false)}
          kind="data_model"
          orgId={orgId!}
        />
      )}

      <ExportDataModelModal
        orgId={orgId!}
        orgName={org?.name}
        status={modelStatus}
        tables={tables}
        open={showExportModel}
        onClose={() => setShowExportModel(false)}
      />

      <ImportDataModelModal
        orgId={orgId!}
        file={modelFile}
        onClose={() => setModelFile(null)}
        onImported={(res) => {
          // Both caches: the import creates and extends tables, and lands this
          // org on the bundle's version number.
          qc.invalidateQueries({ queryKey: ['tables', orgId] })
          qc.invalidateQueries({ queryKey: ['data-model', orgId] })
          setModelFile(null)
          const created = res.created.length
          const matched = res.matched.length
          setTransferMsg(
            `Data model imported — ${created} table${created === 1 ? '' : 's'} created, ` +
            `${matched} matched, ${res.fields_added} column${res.fields_added === 1 ? '' : 's'} added` +
            (res.records.written ? `, ${res.records.written} row(s) loaded` : '') +
            (res.data_model_version ? `. This org is now at v${res.data_model_version.version_number}.` : '.'),
          )
        }}
      />

    </div>
  )
}


/** The rarely used data-model and table transfers, out of the toolbar. */
function MoreMenu({ items }: { items: Array<{ label: string; icon: LucideIcon; show: boolean; onClick: () => void }> }) {
  const visible = items.filter((i) => i.show)
  if (visible.length === 0) return null
  return (
    <DropdownMenu.Root>
      <DropdownMenu.Trigger asChild>
        <Button size="sm" variant="outline" title="More">
          <MoreHorizontal className="h-4 w-4" />More
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content align="end" sideOffset={4}
          className="z-50 min-w-[220px] rounded-md border border-border bg-popover p-1 shadow-lg">
          {visible.map((i) => (
            <DropdownMenu.Item key={i.label} onSelect={i.onClick}
              className="flex items-center gap-2 rounded px-2 py-1.5 text-sm text-foreground outline-none cursor-pointer data-[highlighted]:bg-muted">
              <i.icon className="h-4 w-4 text-muted-foreground" />{i.label}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}

