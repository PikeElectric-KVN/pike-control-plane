import { useRef, useState } from 'react'
import { X, MessageSquare, AlignLeft, Paperclip, Upload, Pencil, Eye } from 'lucide-react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { loadRecordLabel } from '@/utils/recordLabels'
import { tablesApi } from '@/api/tables'
import { fieldsApi } from '@/api/fields'
import { RelationDisplay } from '@/components/ui/RelationPickerCell'
import { LookupDisplay } from '@/components/ui/LookupCell'
import { StatusChip } from '@/components/ui/status-chip'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/utils/cn'
import type { Field, TableRecord } from '@/types'
import { fieldLabel } from '@/utils/formatters'
import { formatFieldValue } from './recordFormat'
import { RecordActivity } from './RecordActivity'
import { FilePreviewModal, ImageMarkupEditor } from '@/components/tables/FileAttachmentTools'
import { isImageSrc, extractFilename, isBlobRef } from '@/components/tables/fileAttachmentUtils'
import { useAttachmentAppId } from '@/components/tables/AttachmentContext'
import { AttachmentImage } from '@/components/tables/AttachmentImage'
import { uploadAttachment } from '@/components/tables/useFileUpload'

type Tab = 'details' | 'activity'

export interface RecordDetailPanelProps {
  tableId: string
  /** A record the caller already has in hand. Pass this OR `recordId`. */
  record?: TableRecord | null
  /** Fields for `record`. Omit and the panel loads them itself — a widget that
   *  drilled in from a chip or a card holds ids, not a field list. */
  fields?: Field[]
  /** Fetch the record by id. This is the path every drill-down takes. */
  recordId?: string | null
  /** The published portal's routes don't carry `:orgId`, so callers there pass
   *  it explicitly. Falls back to the route param for the table page. */
  orgId?: string
  onClose: () => void
}

function FileValue({ val, editable, onChange, storageMode }: { val: unknown; editable: boolean; onChange?: (v: string) => void; storageMode?: 'blob' | 'embedded' | null }) {
  const appId = useAttachmentAppId()
  const useBlob = storageMode === 'blob' && !!appId
  const inputRef = useRef<HTMLInputElement>(null)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const str = val ? String(val) : ''
  const isDataUri = str.startsWith('data:')
  const isUrl = str.startsWith('http://') || str.startsWith('https://')
  const isViewable = isDataUri || isUrl || isBlobRef(str)
  const name = extractFilename(str, 'file')
  const isImage = isImageSrc(str)

  async function handleFileChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || !onChange) return
    setBusy(true)
    try {
      onChange(await uploadAttachment(file, 'file', { appId, useBlob }))
    } catch (err) {
      alert((err as Error).message || 'Upload failed.')
    } finally {
      setBusy(false)
    }
  }

  if (!str) {
    if (!editable) return <span className="text-muted-foreground">—</span>
    return (
      <div>
        <button
          type="button"
          onClick={() => inputRef.current?.click()}
          className="inline-flex items-center gap-1.5 text-xs text-primary hover:underline"
        >
          <Upload className="h-3.5 w-3.5" /> Upload file
        </button>
        <input ref={inputRef} type="file" className="sr-only" onChange={handleFileChange} />
      </div>
    )
  }

  return (
    <div className="flex items-start gap-3">
      {isImage && isViewable ? (
        <button
          type="button"
          onClick={() => setPreviewOpen(true)}
          className="h-16 w-16 shrink-0 rounded border border-border overflow-hidden hover:ring-1 hover:ring-primary"
          title="Click to preview"
        >
          <AttachmentImage appId={appId} value={str} alt={name} className="h-full w-full object-cover" />
        </button>
      ) : (
        <div className="h-16 w-16 shrink-0 rounded border border-border bg-muted/30 flex items-center justify-center">
          <Paperclip className="h-5 w-5 text-muted-foreground" />
        </div>
      )}
      <div className="flex-1 min-w-0">
        {isViewable ? (
          <button
            type="button"
            onClick={() => setPreviewOpen(true)}
            className="text-sm text-primary hover:underline truncate block text-left max-w-full"
            title={name}
          >
            {name}
          </button>
        ) : (
          <span className="text-sm text-foreground">{name}</span>
        )}
        {editable && (
          <div className="flex items-center gap-2 mt-1.5 flex-wrap">
            {isViewable && (
              <button
                type="button"
                onClick={() => setPreviewOpen(true)}
                className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                title="Preview"
              >
                <Eye className="h-3 w-3" /> View
              </button>
            )}
            {isImage && isViewable && !isBlobRef(str) && (
              <button
                type="button"
                onClick={() => setEditOpen(true)}
                className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary"
                title="Edit image"
              >
                <Pencil className="h-3 w-3" /> Edit
              </button>
            )}
            <button
              type="button"
              onClick={() => inputRef.current?.click()}
              disabled={busy}
              className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary disabled:opacity-40"
              title="Replace file"
            >
              <Upload className="h-3 w-3" /> Replace
            </button>
            <button
              type="button"
              onClick={() => onChange?.('')}
              className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-destructive"
              title="Remove"
            >
              <X className="h-3 w-3" /> Remove
            </button>
            <input ref={inputRef} type="file" className="sr-only" onChange={handleFileChange} />
          </div>
        )}
      </div>
      {previewOpen && (
        <FilePreviewModal
          open={previewOpen}
          src={str}
          fileName={name}
          appId={appId}
          onClose={() => setPreviewOpen(false)}
        />
      )}
      {editOpen && (
        <ImageMarkupEditor
          open={editOpen}
          src={str}
          fileName={name}
          onSave={(v) => { onChange?.(v); setEditOpen(false) }}
          onClose={() => setEditOpen(false)}
        />
      )}
    </div>
  )
}

function DetailsTab({ record, fields, orgId, tableId }: { record: TableRecord; fields: Field[]; orgId: string; tableId: string }) {
  const qc = useQueryClient()
  const displayFields = fields.filter((f) => f.name !== 'id')

  const updateMutation = useMutation({
    mutationFn: (changes: Record<string, unknown>) =>
      tablesApi.updateRecord(orgId, tableId, String(record.id), changes),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['records', tableId] })
      qc.invalidateQueries({ queryKey: ['all-records', tableId] })
    },
  })

  return (
    <div className="divide-y divide-border">
      {displayFields.map((field) => {
        const val = record[field.name]
        const isRelation = field.field_type === 'relation' && !!field.related_table_id
        const fileEditable = !field.is_system && !field.is_primary_key && !field.is_readonly
        // A native lookup field stores its bound lookup id in `formula`, so the
        // drawer can resolve the label (and the option's configured color)
        // instead of showing the raw stored key.
        const lookupId = field.field_type === 'lookup' ? (field.formula || '') : ''
        const isStatusy = field.field_type === 'select' || field.field_type === 'multi_select'
        const statusParts = isStatusy && val != null && val !== ''
          ? String(val).split(',').map((s) => s.trim()).filter(Boolean)
          : []
        return (
          <div key={field.id} className="flex items-start gap-3 py-2.5 px-4">
            <span className="w-32 shrink-0 text-xs text-muted-foreground pt-0.5 truncate">{fieldLabel(field)}</span>
            <div className="flex-1 text-sm text-foreground break-words">
              {field.field_type === 'file' ? (
                <FileValue
                  val={val}
                  editable={fileEditable}
                  storageMode={field.attachment_storage}
                  onChange={(v) => updateMutation.mutate({ [field.name]: v })}
                />
              ) : isRelation ? (
                <RelationDisplay orgId={orgId} relatedTableId={field.related_table_id!} recordId={String(val ?? '')} />
              ) : lookupId && val != null && val !== '' ? (
                <LookupDisplay value={val} lookupId={lookupId} />
              ) : statusParts.length > 0 ? (
                <span className="flex flex-wrap items-center gap-1">
                  {statusParts.map((p) => <StatusChip key={p} value={p} />)}
                </span>
              ) : (
                formatFieldValue(val, field)
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}

/**
 * The record detail surface, shared by the table page and by every widget that
 * can drill into a row (calendar chips, kanban cards, timeline bars, KPI tiles).
 *
 * Two ways in:
 *  - `record` + `fields` — the table page already has both, so nothing is
 *    refetched and the drawer opens instantly.
 *  - `recordId` alone — a widget holds an id and nothing else, so the panel
 *    fetches the row and the field list itself. Both queries are cached under
 *    the same keys the rest of the app uses, so this is usually a cache hit.
 */
export function RecordDetailPanel({
  tableId,
  record: recordProp,
  fields: fieldsProp,
  recordId: recordIdProp,
  orgId: orgIdProp,
  onClose,
}: RecordDetailPanelProps) {
  const params = useParams<{ orgId: string }>()
  const orgId = orgIdProp ?? params.orgId ?? ''
  const [tab, setTab] = useState<Tab>('details')

  // The drawer animates out, so it stays mounted with no record for the length
  // of the transition — `open` drives the animation, the ids drive the fetches.
  const recordId = recordProp ? String(recordProp.id) : (recordIdProp ?? null)
  const open = !!recordProp || !!recordIdProp
  const selfFetch = !recordProp && !!recordId

  const { data: fetchedRecord, error: recordError } = useQuery({
    queryKey: ['record', tableId, recordId],
    queryFn: () => tablesApi.getRecord(orgId, tableId, recordId!),
    enabled: selfFetch && !!tableId,
  })
  const { data: fetchedFields, error: fieldsError } = useQuery({
    queryKey: ['fields', tableId],
    queryFn: () => fieldsApi.list(orgId, tableId),
    enabled: !fieldsProp && !!tableId && open,
    staleTime: 300_000,
  })

  const record = recordProp ?? fetchedRecord ?? null
  const fields = fieldsProp ?? fetchedFields ?? []
  // The record's NAME (table title column), not whatever the first field is —
  // that was usually the raw id.
  const { data: recordName } = useQuery({
    queryKey: ['record-label', tableId, recordId, null],
    queryFn: () => loadRecordLabel(tableId, recordId!),
    enabled: !!tableId && !!recordId && open,
    staleTime: 30_000,
  })
  // A drill-down can point at a row the viewer can't read (a published-portal
  // visitor, a deleted record). Say so rather than spinning forever.
  const failed = !!(recordError || fieldsError)
  // Self-fetching means there's a beat before anything is renderable. Without
  // this the panel slides in showing "Record" over an empty body.
  const loading = open && !failed && (!record || fields.length === 0)

  // Comments and history used to be two tabs; they are one feed now, because
  // "who changed the status" and "what did they say about it" are the same
  // question asked twice.
  const TABS = [
    { id: 'details' as Tab, label: 'Details', icon: AlignLeft },
    { id: 'activity' as Tab, label: 'Activity', icon: MessageSquare },
  ]

  return (
    <>
      {/* Backdrop */}
      <div
        className={cn(
          'fixed inset-0 bg-black/20 z-30 transition-opacity',
          open ? 'opacity-100' : 'opacity-0 pointer-events-none',
        )}
        onClick={onClose}
      />

      {/* Drawer */}
      <div
        className={cn(
          'fixed top-0 right-0 h-full w-[400px] bg-card border-l border-border z-40 flex flex-col',
          'transition-transform duration-200',
          open ? 'translate-x-0' : 'translate-x-full',
        )}
      >
        {/* Header */}
        <div className="flex items-center gap-2 px-4 py-3 border-b border-border shrink-0">
          <span className="flex-1 text-sm font-semibold text-foreground truncate">
            {recordName ?? 'Record'}
          </span>
          <button
            type="button"
            onClick={onClose}
            className="text-muted-foreground hover:text-foreground transition-colors"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Tabs */}
        <div className="flex border-b border-border shrink-0">
          {TABS.map((t) => (
            <button
              key={t.id}
              type="button"
              onClick={() => setTab(t.id)}
              className={cn(
                'flex items-center gap-1.5 px-4 py-2.5 text-sm transition-colors border-b-2 -mb-px',
                tab === t.id
                  ? 'border-primary text-primary font-medium'
                  : 'border-transparent text-muted-foreground hover:text-foreground',
              )}
            >
              <t.icon className="h-3.5 w-3.5" />
              {t.label}
            </button>
          ))}
        </div>

        {/* Content */}
        <div className="flex-1 overflow-hidden">
          {loading && (
            <div className="px-4 py-3 space-y-2">
              {[1, 2, 3, 4, 5].map((i) => <Skeleton key={i} className="h-9" />)}
            </div>
          )}
          {failed && (
            <p className="px-4 py-8 text-center text-sm text-muted-foreground">
              This record could not be loaded — it may have been deleted, or you may not have
              permission to view it.
            </p>
          )}
          {!loading && !failed && record && (
            <>
              {tab === 'details' && (
                <div className="overflow-y-auto h-full">
                  <DetailsTab record={record} fields={fields} orgId={orgId} tableId={tableId} />
                </div>
              )}
              {tab === 'activity' && (
                <RecordActivity
                  orgId={orgId}
                  tableId={tableId}
                  recordId={String(record.id)}
                  fields={fields}
                />
              )}
            </>
          )}
        </div>
      </div>
    </>
  )
}
