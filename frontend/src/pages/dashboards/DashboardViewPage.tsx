import React, { useContext } from 'react'
import { useQuery, useMutation, useQueryClient, useQueries } from '@tanstack/react-query'
import { useParams, useNavigate, useLocation } from 'react-router-dom'
import { useState, useRef, useEffect, useMemo, useCallback } from 'react'
import { ArrowLeft, Settings2, CheckCircle2, FileText, ChevronLeft, ChevronRight, Search, X, Plus, Trash2, Check, Link2, Columns3, Filter, Download, Upload, BookmarkCheck, Save, ArrowUp, ArrowDown, ChevronsUpDown, Hash, Calendar, Clock, ToggleLeft, Mail, Link, List, Paperclip, Pencil, Phone, RefreshCw, AlignLeft, AlertCircle, Maximize2, Minimize2, Layers, LayoutGrid, Target, TrendingUp, TrendingDown, Play, Loader2 } from 'lucide-react'
import { startOfWeek, startOfMonth, startOfQuarter, startOfYear, subWeeks, subMonths, subQuarters, subYears } from 'date-fns'
import { dashboardsApi, reportsApi } from '@/api/reports'
import { orgsApi } from '@/api/orgs'
import { formsApi } from '@/api/forms'
import { lookupsApi } from '@/api/lookups'
import { rulesApi, evaluateVisibilityPredicate, evaluateConditionTree, type VisibilityPredicate, type ConditionTree } from '@/api/rules'
import { workflowsApi } from '@/api/workflows'
import { membersApi } from '@/api/members'
import { CustomPageFrame } from '@/components/custom-page/CustomPageFrame'
import { pageParamsFromUrl, RECORD_PARAM } from '@/utils/navParams'
import { FormPopupModal } from '@/components/tables/FormPopupModal'
import { RecordSwitcher } from '@/components/forms/RecordSwitcher'
import { CellViewModal } from '@/components/tables/CellViewModal'
import { FilePreviewModal, ImageMarkupEditor } from '@/components/tables/FileAttachmentTools'
import {
  isImageSrc, extractFilename, embedFilename, getDisplayableSrc,
  FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_LABEL,
  SVG_UPLOAD_LIMIT_BYTES, SVG_UPLOAD_LIMIT_LABEL,
  isStandaloneSvg, rasterToStandaloneSvg,
  unwrapSvgDataUri, isBlobRef,
} from '@/components/tables/fileAttachmentUtils'
import { AttachmentAppProvider, useAttachmentAppId } from '@/components/tables/AttachmentContext'
import { AttachmentImage } from '@/components/tables/AttachmentImage'
import { tablesApi } from '@/api/tables'
import { sectionsApi } from '@/api/sections'
import { DataGridViewPage } from '@/pages/data-grids/DataGridViewPage'
import { dataGridsApi } from '@/api/dataGrids'
import { AgentChatWidget } from '@/components/widgets/AgentChatWidget'
import { viewsApi } from '@/api/views'
import { UserPickerCell, UserDisplay } from '@/components/ui/UserPickerCell'
import { RelationPickerCell, RelationDisplay } from '@/components/ui/RelationPickerCell'
import { LookupCell, LookupDisplay, LookupPickerSelect } from '@/components/ui/LookupCell'
import { useScopeChain, useGlobalFilteredRows } from '@/components/ui/GlobalFilterPanel'
import { useOnlineStatus } from '@/hooks/useOnlineStatus'
import {
  corpusQueryKey, CORPUS_LIMIT, resolveRecords, useAllRecordsOfflineAware,
  offlineCreateRecord, offlineUpdateRecord, offlineDeleteRecord,
} from '@/lib/offlineRecords'
import { toast } from '@/components/ui/toaster'
import { useAuthStore } from '@/store/authStore'
import { resolveDefaultValue } from '@/utils/defaults'
import { computeCreateDefaults } from '@/utils/formDefaults'
import { formFieldView, linkOf, renderedTable } from '@/utils/links'
import { fieldLabel, relatedLayout } from '@/utils/formLayout'
import { savedViewsApi } from '@/api/savedViews'
import type { ColumnFilter, SavedViewConfig, TableRecord, TableSavedView } from '@/types'
import { MarkdownText } from '@/components/ui/markdown-text'
import { designerApi } from '@/api/designer'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Input, Textarea } from '@/components/ui/input'
import { cn } from '@/utils/cn'
import { RecordDetailPanel } from '@/components/records/RecordDetailPanel'
import { isIdColumn, titleColumn } from '@/utils/recordLabels'
import { formatDate, formatDateTime, formatCurrency, formatDisplay, formatNumber, formatPercent } from '@/utils/formatters'
import { computeLookupMatches } from '@/utils/lookupSearch'
import { TableReport, SummaryReport, ChartReport, ReportSearchBar } from '@/components/reports/reportRenderers'
import type { ReportColumnOverride, RowColorCoding } from '@/pages/reports/reportEditShared'
import { PAGE_ICON_MAP } from './DashboardBuilderPage'
import type {
  TabDef, WidgetDef, WidgetConfig, RowDef, CellDef, StatDef, StatAggregate, DeltaPeriod,
} from './DashboardBuilderPage'
import { Timeline, TimelineItem } from '@/components/ui/timeline'
import { PublishedSectionsContext, PublishedFormsContext, PublishedReportsContext, PortalNavContext } from './publishedContexts'
import { KanbanBoard, KanbanSearchBar, type KanbanConfig } from '@/pages/kanbans/KanbanBuilderPage'
import { ScheduleViewPanel, ScheduleSearchBar, type ScheduleConfig } from '@/pages/schedules/ScheduleBuilderPage'
import { ChartRenderer } from '@/pages/charts/ChartBuilderPage'
import { MapWidget } from '@/pages/maps/MapBuilderPage'
import { TimesheetGrid, WeekJumpPicker } from '@/pages/timesheets/TimesheetBuilderPage'
import type { MapConfig, TimesheetConfig } from '@/types/report'
import type { ChartConfig } from '@/types'
import type { RenderableFormField, FormTab, Field, FormField, TableRelationship } from '@/types'
import { FieldInput } from '@/pages/forms/FormEntryPage'
import type { DataGridAttachment, Form } from '@/types/form'
import { StatusChip } from '@/components/ui/status-chip'
import { legacyFilterDict } from '@/components/tables/ColumnFilterControl'
import { useCrossFilterControl, useCrossFilterFor, useOwnCrossFilter } from './crossFilterContext'
import {
  widgetChrome, frameClass, frameStyle, padClass, headerPadClass, alignClass, alignItemsClass,
  accentStyle, justifyClass, rowGridClass, rowLayout, stripDuplicateTitle, rowHeightClass, isStretchHeight,
  visibleRowCells, widgetRoleGate, roleAllows, fillsCell, isFixedHeight,
} from '@/components/dashboards/widgetPresentation'
import { useAutoRefresh } from '@/lib/widgetRefresh'
import { WidgetRefreshProvider } from '@/components/dashboards/WidgetRefreshProvider'
import { NavTrail } from '@/components/layout/NavTrail'
import { useNavTrail, crumbNavigator, type Crumb } from '@/components/layout/useNavTrail'
import type { PageLayoutMeta } from './pageLayout'
import { WidgetEmpty, WidgetError } from '@/components/dashboards/WidgetEmpty'
import {
  TextWidget, DividerWidget, SpacerWidget, ImageWidget,
} from '@/components/dashboards/primitives'
import {
  applyColumnFilters, filtersKey, mergeSelectionFilters, selectedSliceNames, sliceToFilters,
} from '@/utils/crossFilter'
import { CrossFilterProvider } from '@/components/dashboards/CrossFilterBar'
import { WidgetDrillButton } from '@/components/dashboards/DrillDownButton'
import { FilterBarWidget } from '@/components/dashboards/FilterBarWidget'
import { recordPageUrl, useOpenRecord, useStaticDrillTarget } from '@/components/dashboards/recordTarget'
import { useRecordDrill } from '@/components/records/useRecordDrill'

// System columns hidden from Kanban/Schedule field-filter dropdowns. Module-scope
// so the reference is stable across renders (avoids re-creating the Set each render
// and the exhaustive-deps churn that would cause in the memos that read it).
const SYSTEM_FIELDS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])
// Date-like field types excluded from the Schedule field-filter dropdown.
const DATE_TYPES = new Set(['date', 'datetime', 'timestamp'])


/**
 * Read-only cell display for a record value. Renders a checkbox for boolean
 * values (by explicit field type OR by value heuristic so it works in
 * surfaces that don't plumb field type info through). Date/datetime get
 * humanised via the formatters. Everything else falls back to String().
 */
function renderCellDisplay(value: unknown, fieldType?: string): React.ReactNode {
  if (value == null || value === '') {
    return <span className="text-muted-foreground/40 italic">—</span>
  }
  const isBool = fieldType === 'boolean'
    || value === true || value === false
    || value === 'true' || value === 'false'
  if (isBool) {
    const checked = value === true || value === 'true'
    return (
      <input
        type="checkbox"
        checked={checked}
        readOnly
        tabIndex={-1}
        className="h-3.5 w-3.5 rounded pointer-events-none align-middle"
      />
    )
  }
  if (fieldType === 'date') return formatDate(String(value))
  if (fieldType === 'datetime' || fieldType === 'timestamp') return formatDateTime(String(value))
  if (fieldType === 'currency') return formatCurrency(value)
  if (fieldType === 'percent') return formatPercent(value)
  if (fieldType === 'number') return formatNumber(value)
  if (fieldType === 'file') return <FileCellDisplay value={value} />
  if (fieldType === 'svg') return <SvgCellDisplay value={value} />
  // Status-style columns get a colored chip. No lookup id is plumbed through
  // here, so the color comes from the hash fallback rather than a configured
  // lookup color — still consistent product-wide, since the hash is stable.
  if (fieldType === 'select' || fieldType === 'multi_select') {
    const parts = String(value).split(',').map((s) => s.trim()).filter(Boolean)
    return (
      <span className="flex flex-wrap items-center gap-1">
        {parts.map((p) => <StatusChip key={p} value={p} />)}
      </span>
    )
  }
  return String(value)
}

/**
 * Compact attachment cell renderer. Without this, file cells dumped the full
 * base64 data URI into the row as plain text, which (a) looked broken and (b)
 * blew up cell widths. When `onChange` is provided the cell also exposes
 * inline edit / replace / remove actions (images get a markup editor).
 */
function FileCellDisplay({ value, onChange }: { value: unknown; onChange?: (v: string) => void }) {
  const [previewOpen, setPreviewOpen] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  // Optimistic local cache for the latest save. When the user saves new
  // markings via the editor (or uploads a replacement), the new value lands
  // here immediately so reopening before the React Query refetch finishes
  // shows the fresh sidecar instead of the stale prop. Cleared once the
  // upstream `value` matches.
  const [optimistic, setOptimistic] = useState<string | null>(null)
  // Reconcile the optimistic value once the upstream prop catches up. Guarded
  // set-during-render — converges in a single pass, so no effect is needed.
  if (optimistic !== null && String(value ?? '') === optimistic) {
    setOptimistic(null)
  }

  const str = optimistic ?? (value ? String(value) : '')
  const isDataUri = str.startsWith('data:')
  const isUrl = str.startsWith('http://') || str.startsWith('https://')
  const isViewable = isDataUri || isUrl
  const name = extractFilename(str, 'file')
  const isImage = isImageSrc(str)

  const handleNewValue = (v: string) => {
    setOptimistic(v)
    onChange?.(v)
  }

  function handleFile(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0]
    if (!file || !onChange) return
    if (file.size > FILE_SIZE_LIMIT_BYTES) {
      alert(`File too large — max ${FILE_SIZE_LIMIT_LABEL}`)
      return
    }
    const reader = new FileReader()
    reader.onload = (ev) => {
      const raw = ev.target?.result as string
      handleNewValue(embedFilename(raw, file.name))
    }
    reader.readAsDataURL(file)
    e.target.value = ''
  }

  if (!str) {
    if (!onChange) return <span className="text-muted-foreground/40 italic">—</span>
    return (
      <>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); inputRef.current?.click() }}
          className="inline-flex items-center gap-1 text-muted-foreground/60 hover:text-primary"
        >
          <Upload className="h-3 w-3" /> Upload
        </button>
        <input ref={inputRef} type="file" className="sr-only" onChange={handleFile} />
      </>
    )
  }

  if (!isViewable) {
    return (
      <span className="inline-flex items-center gap-1 text-muted-foreground">
        <Paperclip className="h-3 w-3 shrink-0" />
        <span className="truncate max-w-[140px]" title={String(value)}>{String(value)}</span>
      </span>
    )
  }

  return (
    <span className="inline-flex items-center gap-1.5 max-w-full" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        onClick={() => setPreviewOpen(true)}
        className="inline-flex items-center gap-1.5 text-primary hover:underline max-w-full"
        title={name}
      >
        {isImage ? (
          <img src={getDisplayableSrc(str)} alt={name} className="h-5 w-5 object-cover rounded border border-border shrink-0" />
        ) : (
          <Paperclip className="h-3 w-3 shrink-0" />
        )}
        <span className="truncate max-w-[120px]">{name}</span>
      </button>
      {onChange && (
        <>
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="shrink-0 text-muted-foreground/40 hover:text-primary"
            title="Replace"
          >
            <Upload className="h-3 w-3" />
          </button>
          <button
            type="button"
            onClick={() => handleNewValue('')}
            className="shrink-0 text-muted-foreground/40 hover:text-destructive"
            title="Remove"
          >
            <X className="h-3 w-3" />
          </button>
          <input ref={inputRef} type="file" className="sr-only" onChange={handleFile} />
        </>
      )}
      {previewOpen && (
        <FilePreviewModal open={previewOpen} src={str} fileName={name} onClose={() => setPreviewOpen(false)} />
      )}
    </span>
  )
}


/** Cell for `svg` columns. Always renders the value as an inline image
 *  (browsers render `image/svg+xml` data URIs natively). Image uploads are
 *  auto-wrapped into a standalone SVG so the stored value is always a self-
 *  contained SVG file. Pencil button opens the markup editor in SVG mode —
 *  save produces a single browser-compatible SVG. Download serves that SVG
 *  file as `.svg` (image + markings, one file). */
function SvgCellDisplay({ value, onChange }: { value: unknown; onChange?: (v: string) => void }) {
  const appId = useAttachmentAppId()
  const [previewOpen, setPreviewOpen] = useState(false)
  const [editOpen, setEditOpen] = useState(false)
  const inputRef = useRef<HTMLInputElement>(null)

  // Optimistic local cache so save + immediate reopen sees the new value
  // before React Query refetches. Cleared when the prop catches up.
  const [optimistic, setOptimistic] = useState<string | null>(null)
  // Reconcile the optimistic value once the upstream prop catches up. Guarded
  // set-during-render — converges in a single pass, so no effect is needed.
  if (optimistic !== null && String(value ?? '') === optimistic) {
    setOptimistic(null)
  }

  const str = optimistic ?? (value ? String(value) : '')
  const name = extractFilename(str, 'image.svg')

  const handleNewValue = (v: string) => {
    setOptimistic(v)
    onChange?.(v)
  }

  // Upload path: any image type is welcome — JPG, PNG, WebP, GIF, or an
  // existing SVG. Rasters get auto-wrapped into a standalone SVG carrying
  // the original bytes as a base64 <image> element. Existing SVGs are
  // stored as-is.
  const handleFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    if (!file || !onChange) return
    if (file.size > SVG_UPLOAD_LIMIT_BYTES) {
      alert(`File too large — max ${SVG_UPLOAD_LIMIT_LABEL}`)
      return
    }
    const reader = new FileReader()
    reader.onload = async (ev) => {
      const raw = ev.target?.result as string
      try {
        if (isStandaloneSvg(raw) || file.type === 'image/svg+xml') {
          // SVG file upload — unwrap the data URI to raw `<svg>…</svg>`
          // XML so the stored value matches the canonical format for
          // this column (and Raw downloads / DB inspects show real SVG,
          // not `data:image/svg+xml;…`).
          handleNewValue(unwrapSvgDataUri(raw))
        } else {
          // Raster — wrap into a self-contained SVG (also raw XML).
          const svgValue = await rasterToStandaloneSvg(raw, file.name)
          handleNewValue(svgValue)
        }
      } catch (err) {
        alert(`Failed to convert image: ${(err as Error).message}`)
      }
    }
    reader.readAsDataURL(file)
    e.target.value = ''
  }

  if (!str) {
    if (!onChange) return <span className="text-muted-foreground/40 italic">—</span>
    return (
      <>
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); inputRef.current?.click() }}
          className="inline-flex items-center gap-1 text-muted-foreground/60 hover:text-primary"
        >
          <Upload className="h-3 w-3" /> Upload
        </button>
        <input ref={inputRef} type="file" accept="image/*" className="sr-only" onChange={handleFile} />
      </>
    )
  }

  return (
    <span className="inline-flex items-center gap-1.5 max-w-full" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        onClick={() => setPreviewOpen(true)}
        className="inline-flex items-center gap-1.5 text-primary hover:underline max-w-full"
        title={name}
      >
        <AttachmentImage appId={appId} value={str} alt={name} className="h-5 w-5 object-cover rounded border border-border shrink-0" />
        <span className="truncate max-w-[120px]">{name}</span>
      </button>
      {onChange && (
        <>
          {!isBlobRef(str) && (
          <button
            type="button"
            onClick={() => setEditOpen(true)}
            className="shrink-0 text-muted-foreground/40 hover:text-primary"
            title="Edit markings"
          >
            <Pencil className="h-3 w-3" />
          </button>
          )}
          <button
            type="button"
            onClick={() => inputRef.current?.click()}
            className="shrink-0 text-muted-foreground/40 hover:text-primary"
            title="Replace"
          >
            <Upload className="h-3 w-3" />
          </button>
          <button
            type="button"
            onClick={() => handleNewValue('')}
            className="shrink-0 text-muted-foreground/40 hover:text-destructive"
            title="Remove"
          >
            <X className="h-3 w-3" />
          </button>
          <input ref={inputRef} type="file" accept="image/*" className="sr-only" onChange={handleFile} />
        </>
      )}
      {previewOpen && (
        <FilePreviewModal open={previewOpen} src={str} fileName={name} appId={appId} onClose={() => setPreviewOpen(false)} />
      )}
      {editOpen && onChange && (
        <ImageMarkupEditor
          open={editOpen}
          src={str}
          fileName={name || 'image.svg'}
          format="svg"
          onSave={(v) => { handleNewValue(v); setEditOpen(false) }}
          onClose={() => setEditOpen(false)}
        />
      )}
    </span>
  )
}

// ── Inline form widget ───────────────────────────────────────────────────────

function InlineFormWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const qc = useQueryClient()
  // Used for the ?record= deep-link below. Reactive, so navigating between
  // records on the same page re-hydrates the form without a reload.
  const formWidgetLocation = useLocation()
  const formWidgetNavigate = useNavigate()
  // Where a child grid's rows open: the page configured on the attachment
  // (Form Builder › "Rows open on", or set by create_record_page). Unset, the
  // published app opens the record panel (it has no standard record page);
  // the builder keeps the grid's default, the standard record page.
  const inPortalPath = formWidgetLocation.pathname.startsWith('/published/')
  const [childPanel, setChildPanel] = useState<{ tableId: string; recordId: string; open: boolean } | null>(null)
  const childRowOpener = (attachment: DataGridAttachment, childTableId: string | undefined) => {
    const pageId = attachment.record_page_id
    if (pageId) {
      return (rid: string) => formWidgetNavigate(recordPageUrl(orgId, appId, pageId, rid, inPortalPath))
    }
    if (inPortalPath && childTableId) {
      return (rid: string) => setChildPanel({ tableId: childTableId, recordId: rid, open: true })
    }
    return undefined
  }
  const [values, setValues] = useState<Record<string, string>>({})
  const [recordId, setRecordId] = useState<string | null>(null)
  const [submitted, setSubmitted] = useState(false)
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({})
  const [formError, setFormError] = useState<string | null>(null)
  // `values` as last loaded or saved — see FormEntryPage for the same guard.
  // The record switcher compares against it so switching records can't throw
  // away edits without asking.
  const [baseline, setBaseline] = useState<Record<string, string>>({})
  // A loaded record opens as a read view; Edit switches the header to inputs.
  // A new record (no recordId) is always in edit mode.
  const [editing, setEditing] = useState(false)
  const [relatedIdx, setRelatedIdx] = useState(0)

  const publishedForms = useContext(PublishedFormsContext)
  const inPortal = publishedForms !== null
  const snapshotForm = publishedForms?.[widget.source_id]

  const { data: liveForm } = useQuery({
    queryKey: ['form', widget.source_id],
    queryFn: () => formsApi.get(orgId, appId, widget.source_id),
    enabled: !!widget.source_id && !inPortal,
  })
  const form = inPortal ? snapshotForm : liveForm

  const { data: liveFormFields = [] } = useQuery({
    queryKey: ['form-fields', widget.source_id],
    queryFn: () => formsApi.listFields(orgId, appId, widget.source_id),
    enabled: !!widget.source_id && !inPortal,
  })
  const formFields = useMemo<RenderableFormField[]>(
    () => (inPortal ? (snapshotForm?.fields ?? []) : liveFormFields),
    [inPortal, snapshotForm, liveFormFields],
  )

  const { data: table } = useQuery({
    queryKey: ['table', form?.table_id],
    queryFn: () => tablesApi.get(orgId, form!.table_id),
    enabled: !!form?.table_id,
    staleTime: 0,

    // Link columns render like native user / lookup / relation columns.
    select: renderedTable,
  })

  const isOnline = useOnlineStatus()

  // Online record search now lives in RecordSwitcher, which queries THIS
  // table's records directly (paged, uncapped) instead of filtering a global
  // search capped at five rows per table.

  // The offline corpus for client-side search + record load. The prewarm
  // already populated this key (corpusQueryKey) on the first online visit and
  // persisted it to IndexedDB. We only fetch it ourselves when OFFLINE — where
  // networkMode 'offlineFirst' returns the persisted value rather than throwing
  // — so an online form widget doesn't pull a corpus it won't use (online
  // search goes through the server endpoint above). When offline, the queryFn's
  // network call fails and RQ serves the cached corpus.
  const { data: offlineRecords = [] } = useQuery({
    queryKey: form?.table_id ? corpusQueryKey(form.table_id) : ['offline-corpus', 'none'],
    queryFn: () => tablesApi.listAllRecords(orgId, form!.table_id, CORPUS_LIMIT),
    enabled: !isOnline && !!form?.table_id,
    staleTime: 60_000,
  })

  const submitMutation = useMutation({
    mutationFn: () =>
      formsApi.submit(orgId, appId, widget.source_id, values, {}, recordId ?? undefined, undefined, {}),
  })

  // Map the form's field-id-keyed `values` to table COLUMN-keyed data, the
  // shape the offline write layer expects. Skips system / read-only / primary-
  // key columns — the server sets those. Used only on the offline path; the
  // online path posts to /forms/{id}/submit which does its own mapping plus
  // formula/child-record handling.
  const mapValuesToColumns = (): Record<string, unknown> => {
    const out: Record<string, unknown> = {}
    if (!table) return out
    for (const ff of sortedFields) {
      const tf = table.fields.find((f) => f.id === ff.field_id)
      if (!tf || tf.is_system || tf.is_primary_key || tf.is_readonly || tf.field_type === 'sequence') continue
      const v = values[ff.field_id]
      if (v === undefined) continue
      out[tf.name] = v === '' ? null : v
    }
    return out
  }

  // Offline save: route through the shared offline layer, which queues the
  // write to the IndexedDB outbox (replayed on reconnect) and optimistically
  // patches the cached corpus so the UI updates immediately. Returns the record
  // id (existing for edits; null for a create whose server id isn't known yet).
  const saveOffline = async (): Promise<string | null> => {
    if (!form) return null
    const data = mapValuesToColumns()
    if (recordId) {
      await offlineUpdateRecord(qc, orgId, form.table_id, recordId, data)
      return recordId
    }
    await offlineCreateRecord(qc, orgId, form.table_id, data)
    return null
  }

  // DataGrid attachments — replaces the deprecated child_sections feature.
  const attachments: DataGridAttachment[] = form?.data_grid_attachments ?? []

  // Lazy-load designer layout + tables only when there are attachments
  // to render (most form widgets won't have any).
  const { data: designerLayoutForFormWidget } = useQuery({
    queryKey: ['designer-layout', orgId, appId],
    queryFn: () => designerApi.getLayout(orgId, appId),
    enabled: !!orgId && !!appId && attachments.length > 0,
    staleTime: 60_000,
  })
  const allRelsForFormWidget: TableRelationship[] = (designerLayoutForFormWidget as { relationships?: TableRelationship[] } | undefined)?.relationships ?? []
  const { data: allTablesForFormWidget = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId, appId),
    enabled: !!orgId && !!appId && attachments.length > 0,
    staleTime: 60_000,
  })
  // The compiler declines to preserve this memo ("memoized in source but not in
  // compilation output") — same bail-out as the default-seeding hooks below. Not
  // a real defect: deps are complete and the sort runs on a copy. The compiler
  // isn't in the build, so this stays hand-memoized.
  // eslint-disable-next-line react-hooks/preserve-manual-memoization
  const sortedFields = useMemo(
    () => [...formFields].sort((a, b) => a.display_order - b.display_order),
    [formFields],
  )
  const isEditMode = !!recordId
  const submitLabel = form?.success_config?.submit_label?.trim()
    || (isEditMode ? 'Save changes' : 'Submit')

  // Edit-mode badge text — see FormEntryPage.recordSummary for the same
  // logic. Falls back to the truncated UUID when no usable label exists.
  const recordSummary = (() => {
    if (!recordId) return ''
    if (!table) return 'Untitled record'
    // The table's title column (as the server names records), then the first
    // plain field — never a computed or numeric value ("24"), and never an id
    // column such as a relationship's FK, whose value is a UUID.
    // The form's record picker title (Settings › Record picker) first.
    const pickerTitle = form?.layout_config?.picker?.title_field?.toLowerCase()
    const named = (pickerTitle ? table.fields.find((f) => f.name.toLowerCase() === pickerTitle) : undefined)
      ?? titleColumn(table)
    const titled = named ? values[named.id] : undefined
    if (titled != null && String(titled).trim() !== '') return String(titled).slice(0, 60)
    for (const ff of sortedFields) {
      const tf = table.fields.find((f) => f.id === ff.field_id)
      if (!tf || tf.is_system || isIdColumn(tf)) continue
      if (['formula', 'number', 'decimal', 'currency', 'integer', 'boolean', 'date', 'datetime'].includes(tf.field_type)) continue
      const v = values[ff.field_id]
      if (v != null && String(v).trim() !== '') return String(v).slice(0, 60)
    }
    return 'Untitled record'
  })()

  // Unsaved-work check for the record switcher's guard. Walks both sides so an
  // edited field and a newly filled one both count.
  const isDirty = (() => {
    for (const k of new Set([...Object.keys(values), ...Object.keys(baseline)])) {
      if ((values[k] ?? '') !== (baseline[k] ?? '')) return true
    }
    return false
  })()

  // Tab handling — same shape as FormEntryPage / FormPopupModal so the
  // tabs author once in the Form Builder show up identically here (Page
  // Builder preview + Published Portal use this renderer).
  const formTabs: FormTab[] = form?.steps_config ?? []
  const hasFormTabs = formTabs.length > 0
  // Record-page layout: grid-only tabs (and grids on no tab) move below the
  // fields, so the header and its lines show on one page. See formLayout.ts.
  const layout = relatedLayout(form as Pick<Form, 'steps_config' | 'layout_config'> | undefined, sortedFields, attachments)
  const headerTabs = layout.below ? layout.fieldTabs : formTabs.map((_, idx) => idx)
  const [activeFormTabIdx, setActiveFormTabIdx] = useState(0)
  const effectiveFormTabIdx = !hasFormTabs
    ? 0
    : headerTabs.includes(activeFormTabIdx) ? activeFormTabIdx : (headerTabs[0] ?? 0)
  // Visibility-kind rules bound to this form's fields — pulled in one
  // call so per-keystroke evaluation stays cheap. Mirrors FormEntryPage.
  const { data: ruleVisibilityByFf = {} } = useQuery({
    queryKey: ['form-visibility-rules', widget.source_id],
    queryFn: () => rulesApi.getFormVisibilityRules(widget.source_id),
    enabled: !!widget.source_id,
    staleTime: 30_000,
  })

  // form_field.id → underlying table_field.id, used by visibility rules
  // that target *other* fields via targets_json.
  const ffToTableField: Record<string, string> = Object.fromEntries(
    sortedFields.map((ff) => [ff.id, ff.field_id]),
  )

  type VisRuleEntry = {
    predicate_json: VisibilityPredicate | null
    condition_json: ConditionTree | null
    targets_json: string[] | null
  }

  const evalVisEntry = (e: VisRuleEntry): boolean => {
    if (e.condition_json) return evaluateConditionTree(e.condition_json, values)
    if (e.predicate_json) return evaluateVisibilityPredicate(e.predicate_json, values)
    return true
  }

  /** Inline condition AND every bound visibility rule (own + targeted
   *  from elsewhere) all pass. */
  const isFieldVisible = (ff: RenderableFormField): boolean => {
    const cond = ff.visibility_condition as VisibilityPredicate | null | undefined
    if (cond && cond.field_id && !evaluateVisibilityPredicate(cond, values)) return false
    const ownRules = (ruleVisibilityByFf[ff.id] ?? []) as VisRuleEntry[]
    for (const e of ownRules) {
      if (!evalVisEntry(e)) return false
    }
    const tableFieldId = ffToTableField[ff.id]
    if (tableFieldId) {
      for (const [otherFfId, entries] of Object.entries(ruleVisibilityByFf)) {
        if (otherFfId === ff.id) continue
        for (const e of (entries as VisRuleEntry[])) {
          if (!(e.targets_json && e.targets_json.includes(tableFieldId))) continue
          if (!evalVisEntry(e)) return false
        }
      }
    }
    return true
  }

  const tabFiltered = hasFormTabs
    ? sortedFields.filter((ff) => (ff.step_number ?? 0) === effectiveFormTabIdx)
    : sortedFields
  const visibleTabFields = tabFiltered.filter(isFieldVisible)
  const visibleTabAttachments = layout.below
    ? attachments.filter((a) => !layout.related.includes(a) && (a.tab_index ?? null) === effectiveFormTabIdx)
    : hasFormTabs
      ? attachments.filter((a) => (a.tab_index ?? null) === effectiveFormTabIdx)
      : attachments

  // Apply field-level + rule-based defaults when the form mounts in create mode.
  // Mirrors FormEntryPage's defaults effect exactly.
  const storeUserForDefaults = useAuthStore((s) => s.user)
  const currentUserIdForDefaults = storeUserForDefaults?.id ?? null
  const tokenForDefaults = useAuthStore((s) => s.token)
  const { data: meUserForDefaults } = useQuery({
    queryKey: ['me'],
    queryFn: () => import('@/api/auth').then((m) => m.authApi.me()),
    staleTime: 300_000,
    enabled: !!tokenForDefaults && !currentUserIdForDefaults,
  })
  const currentUserForDefaults = storeUserForDefaults ?? meUserForDefaults ?? null

  const { data: formDefaultRulesForWidget = [] } = useQuery({
    queryKey: ['form-default-rules', widget.source_id],
    queryFn: () => rulesApi.getFormDefaultRules(widget.source_id),
    enabled: !!widget.source_id && !isEditMode,
    staleTime: 30_000,
  })

  // Deps are complete; the compiler over-infers `table` as a whole. This memo
  // is correct as written — the compiler just isn't in the build.
  // eslint-disable-next-line react-hooks/preserve-manual-memoization
  const computeDefaultFillIns = useCallback((base: Record<string, string> = {}): Record<string, string> => {
    if (!table) return {}
    // Same helper as FormEntryPage / FormPopupModal: rule defaults, field
    // defaults, then name/email of a defaulted user column.
    const onForm = new Set(sortedFields.map((ff) => ff.field_id))
    return computeCreateDefaults({
      entries: formDefaultRulesForWidget,
      fields: table.fields,
      keyFor: (f) => (onForm.has(f.id) ? f.id : null),
      values: base,
      currentUser: currentUserForDefaults,
    })
    // eslint-disable-next-line react-hooks/preserve-manual-memoization -- deps complete; compiler over-infers `table`
  }, [table, sortedFields, currentUserForDefaults, formDefaultRulesForWidget])

  useEffect(() => {
    if (!table || isEditMode) return
    const fillIns = computeDefaultFillIns()
    if (Object.keys(fillIns).length > 0) {
      // Seed form defaults from async config — runs once defaults resolve; the
      // functional update only fills empty fields, so it converges.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setValues((prev) => {
        const next: Record<string, string> = {}
        for (const [k, v] of Object.entries(fillIns)) {
          if (prev[k] == null || prev[k] === '') next[k] = v
        }
        return Object.keys(next).length > 0 ? { ...next, ...prev } : prev
      })
    }
  }, [table, sortedFields.length, isEditMode, computeDefaultFillIns])

  // Re-apply once user id arrives if any fields are still empty
  useEffect(() => {
    if (!table || isEditMode || !currentUserForDefaults?.id || !formDefaultRulesForWidget.length) return
    // Re-seed defaults once the async user id resolves — functional update only
    // fills still-empty fields, so it converges in one render.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setValues((prev) => {
      const patch = computeDefaultFillIns(prev)
      return Object.keys(patch).length ? { ...prev, ...patch } : prev
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentUserForDefaults?.id, isEditMode])

  // Reset form to create-mode, re-seeding defaults immediately
  const reset = useCallback(() => {
    const fillIns = computeDefaultFillIns()
    setValues(fillIns)
    // Seeded defaults aren't user work, so a blank form isn't "dirty".
    setBaseline(fillIns)
    setRecordId(null)
    setFieldErrors({})
    setFormError(null)
    setSubmitted(false)
  }, [computeDefaultFillIns])

  // Map a record's column values to form-field-id keyed values
  const mapRecordToValues = (record: Record<string, unknown>): Record<string, string> => {
    const next: Record<string, string> = {}
    for (const ff of sortedFields) {
      const tableField = table?.fields.find((f) => f.id === ff.field_id)
      if (!tableField) continue
      const v = record[tableField.name]
      next[ff.field_id] = v == null ? '' : String(v)
    }
    return next
  }

  // Load a record into the form (edit mode). Related rows now live inside
  // the embedded DataGrid attachments which manage their own state, so
  // we only have to hydrate the parent record values here.
  // Header refresh: the record as it is now (someone else, or a workflow, may
  // have changed it) plus every related grid on the page. Only offered with no
  // unsaved edits, since reloading replaces what is in the form.
  const [refreshing, setRefreshing] = useState(false)
  const refreshRecord = async () => {
    if (!recordId) return
    setRefreshing(true)
    try {
      await loadRecord(recordId)
      await Promise.all(attachments.map((a) =>
        qc.invalidateQueries({ queryKey: ['data-grid-records', a.data_grid_id] })))
      qc.invalidateQueries({ queryKey: ['record-label'] })
    } finally {
      setRefreshing(false)
    }
  }

  const loadRecord = async (rid: string, fromUrl = false) => {
    if (!form || !table) return
    setFormError(null)
    setFieldErrors({})
    try {
      // Offline: serve the record from the prewarmed corpus instead of a
      // network GET (which would fail). Falls through to the network when the
      // row isn't in the cached set.
      let record: Record<string, unknown> | undefined
      if (!isOnline) {
        record = offlineRecords.find((r) => String(r['id'] ?? '') === rid)
        if (!record) {
          setFormError('That record isn’t available offline. Reconnect to load it.')
          return
        }
      } else {
        record = (await tablesApi.getRecord(orgId, form.table_id, rid)) as Record<string, unknown>
      }
      const next = mapRecordToValues(record)
      setValues(next)
      setBaseline(next)
      setRecordId(rid)
      setSubmitted(false)
      setEditing(false)
    } catch (err) {
      // A 404 on a ?record= deep link almost never means the row was deleted —
      // it means the linking widget points at a record page for a DIFFERENT
      // table, so the id is real but belongs somewhere else. `Record <uuid> not
      // found` tells the person looking at it nothing; name the table instead.
      const status = (err as { response?: { status?: number } }).response?.status
      if (fromUrl && status === 404) {
        setFormError(
          `This page shows ${table.name} records, and the link pointed at a record ` +
          'from a different table. Whatever you clicked needs its own record page.',
        )
        return
      }
      setFormError((err as Error).message ?? 'Failed to load record.')
    }
  }

  // Record deep-link (master-detail). A data_grid widget carrying
  // config.record_page_id sends the user here as ?record=<row id>; a form
  // widget marked config.record_source === 'url' hydrates from that param
  // instead of opening blank, which is what turns it into a record page.
  // Opt-in via config so a page with several form widgets doesn't try to load
  // one record id into all of them, and so a page opened from the sidebar
  // (no param) still falls back to the search picker.
  const urlRecordId = widget.config?.record_source === 'url'
    ? new URLSearchParams(formWidgetLocation.search).get('record')
    : null

  // Somewhere to go back TO, for the Back control in the header band below.
  // A record page is almost always drilled into — a row in a table, a card, a
  // chart — and once here the form fills the screen: on a phone, in an
  // installed app or under a portal with its chrome turned off there is no
  // browser Back to fall back on, and the sidebar may not be rendered either.
  const loadedUrlRecordRef = useRef<string | null>(null)
  useEffect(() => {
    if (!urlRecordId || !form || !table) return
    if (loadedUrlRecordRef.current === urlRecordId) return
    loadedUrlRecordRef.current = urlRecordId
    void loadRecord(urlRecordId, true)
    // loadRecord is re-created every render; the ref guard is what keeps this
    // to one fetch per record id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [urlRecordId, form, table])

  const handleSubmit = () => {
    // Offline: don't POST to /forms/{id}/submit (it would fail and, worse, the
    // server-side formula/child-record logic can't run anyway). Queue a direct
    // record write to the outbox and confirm to the user; it syncs on reconnect.
    if (!isOnline) {
      void (async () => {
        try {
          const editedId = await saveOffline()
          setFieldErrors({})
          setFormError(null)
          toast({
            title: 'Saved offline',
            description: 'Your change is queued and will sync when you reconnect.',
            variant: 'default',
          })
          if (editedId) {
            // Stay in edit mode showing the optimistic values — which are now
            // what's queued for the server, so they no longer count as unsaved.
            setBaseline(values)
            setSubmitted(false)
            setEditing(false)
          } else {
            reset()
            setSubmitted(true)
          }
        } catch {
          setFormError('Could not save offline. Your device storage may be full.')
        }
      })()
      return
    }
    submitMutation.mutate(undefined, {
      onSuccess: (record: unknown) => {
        setFieldErrors({})
        setFormError(null)
        // In edit mode → re-load to refresh child rows + clear pending deletes.
        if (recordId) {
          loadRecord(recordId)
          return
        }
        // In create mode — switch to edit mode for the new record so the user can keep working,
        // OR show a "Submitted" message. Use the returned record's id when available.
        const newId = (record as { id?: string } | null | undefined)?.id
        if (newId) {
          loadRecord(String(newId))
        } else {
          setSubmitted(true)
        }
      },
      onError: (err: unknown) => {
        const e = err as { message?: string; fieldErrors?: Record<string, string> }
        const fe = e.fieldErrors ?? {}
        const errorMsg = e.message ?? 'Submission failed. Please try again.'
        if (Object.keys(fe).length > 0) {
          const mapped: Record<string, string> = {}
          for (const [fieldName, msg] of Object.entries(fe)) {
            const tableField = table?.fields.find((f) => f.name === fieldName)
            const ff = tableField ? sortedFields.find((f) => f.field_id === tableField.id) : null
            mapped[ff ? ff.field_id : fieldName] = msg as string
          }
          setFieldErrors(mapped)
        }
        setFormError(errorMsg)
      },
    })
  }

  const renderInput = (ff: RenderableFormField, tableField: Field | undefined, readView = false) => {
    // Same type / read-only rule as every other form (role locks, a legacy
    // 'readonly' type override, system + auto-number columns).
    const view = formFieldView(ff, tableField)
    const effectiveType = view.type
    const label = fieldLabel(ff, tableField)
    const inputType: Record<string, string> = {
      number: 'number', date: 'date', datetime: 'datetime-local',
      email: 'email', url: 'url', phone: 'tel',
    }

    // Read-only fields render as a value chip — covers form-field-level
    // `ff.is_readonly`, table-field `is_readonly`, system columns, and
    // sequence fields. User-typed fields resolve UUIDs through UserDisplay.
    // Also covers role field-security: a column read-only for THIS role (e.g.
    // Requested By for QEP) shows its value — the server default on create —
    // instead of a picker the server would ignore.
    const link = view.overridden ? null : linkOf(tableField)
    if (view.readonly || readView) {
      const v = values[ff.field_id] ?? ''
      const empty = v === '' || v == null
      let chip
      if (empty) {
        chip = readView
          ? <span className="text-muted-foreground">—</span>
          : <span className="italic text-xs text-muted-foreground">Read-only — set automatically</span>
      } else if (readView && effectiveType === 'boolean') {
        chip = <span>{v === 'true' || v === '1' ? 'Yes' : 'No'}</span>
      } else if (readView && (effectiveType === 'file' || effectiveType === 'svg')) {
        chip = <span className="inline-flex items-center gap-1"><Paperclip className="h-3.5 w-3.5" /> Attached</span>
      } else if (link?.kind === 'table' && link.targetId) {
        chip = <RelationDisplay orgId={orgId} relatedTableId={link.targetId} recordId={v} displayField={ff.relation_display_field ?? link.displayField} />
      } else if (link?.kind === 'lookup' && link.targetId) {
        chip = <LookupDisplay value={v} lookupId={link.targetId} />
      } else if (effectiveType === 'user') {
        chip = <UserDisplay orgId={orgId} userId={v} />
      } else if (effectiveType === 'datetime') {
        chip = <span className="truncate">{formatDateTime(v)}</span>
      } else if (effectiveType === 'date') {
        chip = <span className="truncate">{formatDate(v)}</span>
      } else if (readView) {
        // Money, numbers and percentages read as such ("$2,425.36", not
        // "2425.3600"); a formula column formats by its result type.
        const fmt = effectiveType === 'formula' ? (tableField?.result_format || '') : effectiveType
        const numeric = ['currency', 'percent', 'number', 'decimal', 'integer', 'bigint', 'smallint', 'real', 'double_precision'].includes(fmt)
        chip = <span className="whitespace-pre-wrap break-words">{numeric ? formatDisplay(v, fmt) : v}</span>
      } else {
        chip = <span className="truncate">{v}</span>
      }
      if (readView) {
        // The read view: label over plain value, the way a web page shows a
        // record — no input boxes until the user chooses Edit.
        return (
          <div key={ff.id} className="flex flex-col gap-1 min-w-0">
            <span className="text-xs font-medium text-muted-foreground">{label}</span>
            <div className="text-sm text-foreground min-h-5 min-w-0">{chip}</div>
          </div>
        )
      }
      return (
        <div key={ff.id} className="flex flex-col gap-0.5">
          <span className="text-sm font-medium text-foreground">
            {label}{ff.is_required && <span className="text-destructive ml-0.5">*</span>}
          </span>
          <div className="flex items-center min-h-9 px-3 rounded-md border border-border bg-muted/30 text-sm text-foreground">
            {chip}
          </div>
        </div>
      )
    }

    // Link columns (user / record in a table / lookup list) — including FK
    // columns stored as uuid/text, which this widget used to draw as a plain
    // text box — use the shared form input: picker, names instead of ids,
    // and the field's "also fill" preview on pick.
    if (link) {
      return (
        <div key={ff.id} className="flex flex-col gap-0.5">
          <FieldInput
            ff={ff as FormField}
            tableField={tableField}
            value={values[ff.field_id] ?? ''}
            onChange={(v) => {
              setValues((p) => ({ ...p, [ff.field_id]: v }))
              if (fieldErrors[ff.field_id]) setFieldErrors((p) => ({ ...p, [ff.field_id]: '' }))
            }}
            error={fieldErrors[ff.field_id]}
            orgId={orgId}
            fieldIdByName={(n) => table?.fields.find((f) => f.name === n)?.id}
            onApplyMap={(patch) => setValues((p) => ({ ...p, ...patch }))}
          />
        </div>
      )
    }

    if (effectiveType === 'boolean') {
      return (
        <div key={ff.id} className="flex flex-col gap-0.5">
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input
              type="checkbox"
              checked={values[ff.field_id] === 'true'}
              onChange={(e) => setValues((p) => ({ ...p, [ff.field_id]: e.target.checked ? 'true' : 'false' }))}
              className="h-4 w-4 rounded"
            />
            <span className="font-medium text-foreground">
              {label}{ff.is_required && <span className="text-destructive ml-0.5">*</span>}
            </span>
          </label>
          {fieldErrors[ff.field_id] && (
            <p className="text-xs text-destructive">{fieldErrors[ff.field_id]}</p>
          )}
        </div>
      )
    }

    if (effectiveType === 'rich_text') {
      return (
        <div key={ff.id} className="flex flex-col gap-0.5">
          <Textarea
            label={label + (ff.is_required ? ' *' : '')}
            value={values[ff.field_id] ?? ''}
            onChange={(e) => {
              setValues((p) => ({ ...p, [ff.field_id]: e.target.value }))
              if (fieldErrors[ff.field_id]) setFieldErrors((p) => ({ ...p, [ff.field_id]: '' }))
            }}
            rows={3}
          />
          {fieldErrors[ff.field_id] && (
            <p className="text-xs text-destructive">{fieldErrors[ff.field_id]}</p>
          )}
        </div>
      )
    }

    if (effectiveType === 'relation' && tableField?.related_table_id) {
      const currentVal = values[ff.field_id] ?? ''
      return (
        <div key={ff.id} className="flex flex-col gap-1">
          <span className="text-sm font-medium text-foreground">
            {label}{ff.is_required && <span className="text-destructive ml-0.5">*</span>}
          </span>
          <div className={`flex items-center gap-2 min-h-[36px] rounded-md border bg-surface px-1 ${fieldErrors[ff.field_id] ? 'border-destructive' : 'border-border'}`}>
            {currentVal ? (
              <div className="flex-1 min-w-0">
                <RelationDisplay orgId={orgId} relatedTableId={tableField.related_table_id} recordId={currentVal} />
              </div>
            ) : null}
            <div className={currentVal ? '' : 'w-full'}>
              <RelationPickerCell
                orgId={orgId}
                relatedTableId={tableField.related_table_id}
                value={currentVal}
                onCommit={(id) => { setValues((p) => ({ ...p, [ff.field_id]: id })); setFieldErrors((p) => ({ ...p, [ff.field_id]: '' })) }}
              />
            </div>
          </div>
          {fieldErrors[ff.field_id] && (
            <p className="text-xs text-destructive">{fieldErrors[ff.field_id]}</p>
          )}
        </div>
      )
    }

    if (effectiveType === 'user') {
      const currentVal = values[ff.field_id] ?? ''
      return (
        <div key={ff.id} className="flex flex-col gap-1">
          <span className="text-sm font-medium text-foreground">
            {label}{ff.is_required && <span className="text-destructive ml-0.5">*</span>}
          </span>
          <div className={`flex items-center gap-2 min-h-[36px] rounded-md border bg-surface px-1 ${fieldErrors[ff.field_id] ? 'border-destructive' : 'border-border'}`}>
            {currentVal ? (
              <div className="flex-1 min-w-0">
                <UserDisplay orgId={orgId} userId={currentVal} />
              </div>
            ) : null}
            <div className={currentVal ? '' : 'w-full'}>
              <UserPickerCell
                orgId={orgId}
                value={currentVal}
                onCommit={(id) => { setValues((p) => ({ ...p, [ff.field_id]: id })); setFieldErrors((p) => ({ ...p, [ff.field_id]: '' })) }}
              />
            </div>
          </div>
          {fieldErrors[ff.field_id] && (
            <p className="text-xs text-destructive">{fieldErrors[ff.field_id]}</p>
          )}
        </div>
      )
    }

    // Prefer the per-form-field override lookup_id (set in the Form Builder
    // when a non-lookup column was overridden to "lookup"); fall back to
    // the native table-field lookup id stored in `formula`.
    const lookupId = effectiveType === 'lookup' ? (ff.lookup_id ?? tableField?.formula) : null
    if (effectiveType === 'lookup' && lookupId) {
      const currentVal = values[ff.field_id] ?? ''
      return (
        <div key={ff.id} className="flex flex-col gap-1">
          <span className="text-sm font-medium text-foreground">
            {label}{ff.is_required && <span className="text-destructive ml-0.5">*</span>}
          </span>
          <LookupPickerSelect
            lookupId={lookupId}
            value={currentVal}
            onChange={(v) => {
              setValues((p) => ({ ...p, [ff.field_id]: v }))
              if (fieldErrors[ff.field_id]) setFieldErrors((p) => ({ ...p, [ff.field_id]: '' }))
            }}
            // Match the form's regular <Input> height (h-9) + padding/text so
            // the lookup picker doesn't look squashed next to other fields.
            className={`h-9 px-3 text-sm ${fieldErrors[ff.field_id] ? 'border-destructive' : ''}`}
          />
          {fieldErrors[ff.field_id] && (
            <p className="text-xs text-destructive">{fieldErrors[ff.field_id]}</p>
          )}
        </div>
      )
    }

    return (
      <div key={ff.id} className="flex flex-col gap-0.5">
        <Input
          label={label + (ff.is_required ? ' *' : '')}
          type={inputType[effectiveType] ?? 'text'}
          value={values[ff.field_id] ?? ''}
          onChange={(e) => {
            setValues((p) => ({ ...p, [ff.field_id]: e.target.value }))
            if (fieldErrors[ff.field_id]) setFieldErrors((p) => ({ ...p, [ff.field_id]: '' }))
          }}
          required={ff.is_required}
          className={fieldErrors[ff.field_id] ? 'border-destructive focus-visible:ring-destructive' : ''}
        />
        {fieldErrors[ff.field_id] && (
          <p className="text-xs text-destructive">{fieldErrors[ff.field_id]}</p>
        )}
      </div>
    )
  }

  if (submitted) {
    return (
      <div className="flex flex-col items-center justify-center py-8 text-center">
        <CheckCircle2 className="h-8 w-8 text-success mb-2" />
        <p className="text-sm font-medium text-foreground">Submitted!</p>
        <button
          onClick={reset}
          className="text-xs text-primary hover:underline mt-2"
        >
          Submit another
        </button>
      </div>
    )
  }

  if (sortedFields.length === 0) {
    return (
      <p className="text-sm text-muted-foreground text-center py-6">
        No fields configured for this form.
      </p>
    )
  }

  const submitButton = (
    <Button
      type="submit"
      form={`dashboard-form-${widget.source_id}`}
      size="sm"
      isLoading={submitMutation.isPending}
      title={!isOnline ? 'You are offline — this change will be queued and synced when you reconnect' : undefined}
    >
      {!isOnline ? `${submitLabel} (offline)` : submitLabel}
    </Button>
  )

  const inReadView = !!recordId && !editing
  // Edit is offered when anything on the form is editable for this user.
  const hasEditable = sortedFields.some((ff) => {
    const tf = table?.fields.find((f) => f.id === ff.field_id)
    return !formFieldView(ff, tf).readonly
  })
  const cancelEdit = () => {
    setValues(baseline)
    setFieldErrors({})
    setFormError(null)
    setEditing(false)
  }
  const tableTitle = table?.display_name || table?.name || form?.name || ''
  // 1 / 2 / 3 columns by width; a field's col_span (out of 4) still widens it
  // and long text always takes the full row.
  const spanClass = (ff: RenderableFormField, tf: Field | undefined) => {
    const type = formFieldView(ff, tf).type
    const span = (type === 'textarea' || type === 'rich_text') ? 4 : (ff.col_span ?? 4)
    if (span >= 4) return 'sm:col-span-2 lg:col-span-3'
    if (span === 3) return 'sm:col-span-2'
    return ''
  }

  const renderGrid = (attachment: DataGridAttachment) => {
    const rel = allRelsForFormWidget.find((r) => r.id === attachment.relationship_id)
    if (!rel || !rel.fk_column_name) return null
    // Child is whichever side isn't this form's table (matches the
    // permissive filter used in FormBuilderPage; storage convention
    // for one_to_many vs many_to_one is inconsistent in this codebase).
    const childTableId = rel.from_table_id === form?.table_id ? rel.to_table_id : rel.from_table_id
    const childTable = allTablesForFormWidget.find((t) => t.id === childTableId)
    const label = attachment.label || childTable?.display_name || childTable?.name || 'Related records'
    return !recordId ? (
      <div key={attachment.id} className="rounded-lg border border-dashed border-border bg-card px-3 py-6 text-center">
        <p className="text-xs text-muted-foreground italic">
          Save the parent record first to manage {label} here.
        </p>
      </div>
    ) : (
      // Natural height up to most of the viewport, then the grid scrolls —
      // a table, not a fixed 360px box.
      <div key={attachment.id} className="flex max-h-[70vh] min-h-[220px] flex-col overflow-hidden">
        <DataGridViewPage
          embedded
          hideHeader
          orgId={orgId}
          appId={appId}
          gridId={attachment.data_grid_id}
          parentRecordId={recordId}
          parentFkColumn={rel.fk_column_name}
          onOpenRecord={childRowOpener(attachment, childTableId)}
        />
      </div>
    )
  }
  const relatedLabel = (attachment: DataGridAttachment) => {
    const rel = allRelsForFormWidget.find((r) => r.id === attachment.relationship_id)
    const childTableId = rel ? (rel.from_table_id === form?.table_id ? rel.to_table_id : rel.from_table_id) : null
    const childTable = allTablesForFormWidget.find((t) => t.id === childTableId)
    const byTab = attachment.tab_index != null ? formTabs[attachment.tab_index]?.label : null
    return attachment.label || byTab || childTable?.display_name || childTable?.name || 'Related records'
  }
  const activeRelated = layout.related[relatedIdx < layout.related.length ? relatedIdx : 0]

  return (
    <div className="space-y-4">
      {childPanel && (
        <RecordDetailPanel
          tableId={childPanel.tableId}
          recordId={childPanel.open ? childPanel.recordId : null}
          orgId={orgId}
          onClose={() => setChildPanel((p) => (p ? { ...p, open: false } : p))}
        />
      )}
      {/* Record header: what this is, which record, and the one action that
          matters now — Edit in the read view, Save / Cancel while editing. */}
      <div className="sticky top-0 z-20 -mx-1 flex items-center gap-3 border-b border-border bg-surface/95 px-3 py-2.5 backdrop-blur">
        <div className="min-w-0 flex-1">
          <p className="truncate text-[11px] font-medium uppercase tracking-wide text-muted-foreground">{tableTitle}</p>
          <h2 className="truncate text-lg font-semibold text-foreground">
            {recordId ? recordSummary : `New ${tableTitle ? tableTitle.replace(/s$/, '') : 'record'}`}
            {recordId && editing && isDirty && (
              <span className="ml-2 align-middle text-xs font-normal text-warning">Unsaved changes</span>
            )}
          </h2>
        </div>
        <RecordSwitcher
          compact
          orgId={orgId}
          tableId={form?.table_id}
          table={table}
          recordId={recordId}
          recordLabel={recordSummary}
          picker={form?.layout_config?.picker}
          isDirty={isDirty}
          onSelect={(rid) => { void loadRecord(rid) }}
          onNew={() => { reset(); setEditing(true) }}
          isOnline={isOnline}
          offlineRecords={offlineRecords}
        />
        {recordId && (inReadView || !isDirty) && (
          <Button
            type="button" size="sm" variant="outline"
            onClick={() => { void refreshRecord() }}
            disabled={refreshing || !isOnline}
            title={isOnline ? 'Refresh — reload this record and its related rows' : 'Refresh needs a connection'}
            aria-label="Refresh record"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', refreshing && 'animate-spin')} />
          </Button>
        )}
        {inReadView ? (
          hasEditable && (
            <Button type="button" size="sm" onClick={() => setEditing(true)}>
              <Pencil className="h-3.5 w-3.5" /> Edit
            </Button>
          )
        ) : (
          <>
            {recordId && (
              <Button type="button" size="sm" variant="outline" onClick={cancelEdit}>Cancel</Button>
            )}
            {submitButton}
          </>
        )}
      </div>

      {/* Details: the record's fields — a read view by default. */}
      <section className="rounded-lg border border-border bg-card p-4">
        {hasFormTabs && headerTabs.length > 1 && (
          <div className="-mt-1 mb-4 flex flex-wrap gap-1 border-b border-border">
            {headerTabs.map((idx) => {
              const tab = formTabs[idx]
              const isActive = effectiveFormTabIdx === idx
              const hasError = sortedFields.some(
                (ff) => (ff.step_number ?? 0) === idx && fieldErrors[ff.field_id],
              )
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setActiveFormTabIdx(idx)}
                  className={`flex items-center gap-1.5 px-3 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
                    isActive ? 'border-primary text-primary' : 'border-transparent text-muted-foreground hover:text-foreground'
                  }`}
                >
                  <span>{tab.label}</span>
                  {hasError && <span className="h-1.5 w-1.5 rounded-full bg-destructive shrink-0" title="Has errors" />}
                </button>
              )
            })}
          </div>
        )}
        <form
          id={`dashboard-form-${widget.source_id}`}
          onSubmit={(e) => { e.preventDefault(); handleSubmit() }}
          className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-3"
        >
          {visibleTabFields.map((ff) => {
            const tableField = table?.fields.find((f) => f.id === ff.field_id)
            return (
              <div key={ff.id} className={cn('min-w-0', spanClass(ff, tableField))}>
                {renderInput(ff, tableField, inReadView)}
              </div>
            )
          })}
          {hasFormTabs && visibleTabFields.length === 0 && visibleTabAttachments.length === 0 && (
            <p className="col-span-full text-sm text-muted-foreground italic">No fields on this tab.</p>
          )}
        </form>
        {visibleTabAttachments.length > 0 && (
          <div className="mt-4 space-y-4 border-t border-border pt-4">
            {visibleTabAttachments.map((attachment) => renderGrid(attachment))}
          </div>
        )}
        {formError && <p className="mt-3 text-xs text-destructive">{formError}</p>}
      </section>

      {/* The record's lines, right under it — one as a section, several
          behind a small tab strip below the header (never above it). */}
      {layout.below && activeRelated && (
        <section className="rounded-lg border border-border bg-card p-3">
          {layout.related.length > 1 ? (
            <div className="-mt-1 mb-3 flex flex-wrap gap-1 border-b border-border">
              {layout.related.map((a, idx) => (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => setRelatedIdx(idx)}
                  className={`px-3 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
                    a === activeRelated ? 'border-primary text-primary' : 'border-transparent text-muted-foreground hover:text-foreground'
                  }`}
                >
                  {relatedLabel(a)}
                </button>
              ))}
            </div>
          ) : (
            <h3 className="mb-2 px-1 text-sm font-semibold text-foreground">{relatedLabel(activeRelated)}</h3>
          )}
          {renderGrid(activeRelated)}
        </section>
      )}
    </div>
  )
}

// ── Inline report widget ─────────────────────────────────────────────────────

function InlineReportWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const cfg: WidgetConfig = widget.config ?? {}
  const pageSize = cfg.page_size ?? 10
  const showPagination = cfg.show_pagination ?? true

  const qc = useQueryClient()
  const [page, setPage] = useState(0)
  const [search, setSearch] = useState('')
  const [showFilters, setShowFilters] = useState(false)
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string } | null>(null)
  const offset = page * pageSize

  const publishedReports = useContext(PublishedReportsContext)
  const inPortal = publishedReports !== null

  const { data: liveReport, isLoading: reportLoading } = useQuery({
    queryKey: ['report', widget.source_id],
    queryFn: () => reportsApi.get('', '', widget.source_id),
    enabled: !!widget.source_id && !inPortal,
  })
  const report = inPortal ? (publishedReports?.[widget.source_id] ?? null) : liveReport

  const publishedConfig = report && 'published_config' in report ? report.published_config : undefined
  const reportCfg = ((publishedConfig ?? report?.config) ?? {}) as {
    group_by?: string
    chart_type?: string
    columns?: string[]
    column_overrides?: Record<string, ReportColumnOverride>
    row_color_coding?: RowColorCoding
  }
  // Memoize the override map so its identity is stable across renders (a fresh
  // {} fallback each render would otherwise re-trigger the lookupIds/lookupMatches
  // memos below). `reportCfg.column_overrides` is itself stable — it comes from
  // the React-Query-cached report.
  const columnOverrides = useMemo(
    () => reportCfg.column_overrides ?? {},
    [reportCfg.column_overrides],
  )

  const { data: reportTableInfo } = useQuery({
    queryKey: ['table', report?.table_id],
    queryFn: () => tablesApi.get(orgId, report!.table_id!),
    enabled: !!report?.table_id,
    staleTime: 300_000,
  })

  const reportScopeChain = useScopeChain(reportTableInfo, orgId)

  const lookupIds = useMemo(() => {
    const ids = new Set<string>()
    for (const ov of Object.values(columnOverrides)) {
      if (ov.field_type_override === 'lookup' && ov.lookup_id) ids.add(ov.lookup_id)
    }
    return Array.from(ids)
  }, [columnOverrides])

  const lookupResults = useQueries({
    queries: lookupIds.map((id) => ({
      queryKey: ['lookup-options', id],
      queryFn: () => lookupsApi.resolve(id),
      staleTime: 60_000,
    })),
  })

  const resolvedLookups = useMemo(() => {
    const m: Record<string, Array<{ value: unknown; label: string; extras?: Record<string, unknown> }>> = {}
    lookupIds.forEach((id, i) => { m[id] = (lookupResults[i].data as typeof m[string]) ?? [] })
    return m
  }, [lookupIds, lookupResults])

  const lookupMatches = useMemo(
    () => computeLookupMatches(columnOverrides, resolvedLookups, search),
    [columnOverrides, resolvedLookups, search],
  )

  const { data: reportData, isLoading: dataLoading, isError } = useQuery({
    queryKey: ['report-data', widget.source_id, pageSize, offset, search, reportScopeChain, lookupMatches],
    queryFn: () => reportsApi.getData(widget.source_id, pageSize, offset, search, reportScopeChain ?? undefined, lookupMatches.length ? lookupMatches : undefined),
    enabled: !!widget.source_id,
    staleTime: 30_000,
    placeholderData: (prev) => prev,
    ...useAutoRefresh(),
  })

  const { data: designerLayout } = useQuery({
    queryKey: ['designer', orgId, appId],
    queryFn: () => designerApi.getLayout(orgId, appId),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  // Map field name → field (for linked_form_id / relation cells).
  const fieldByName = useMemo(
    () => Object.fromEntries((reportTableInfo?.fields ?? []).map((f) => [f.name, f])),
    [reportTableInfo],
  )

  // Map column name → related table id (for relation cells lacking related_table_id).
  const relatedTableByColName = useMemo(() => {
    const fields: Array<{ id: string; name: string }> = reportTableInfo?.fields ?? []
    const nameById = new Map(fields.map((f) => [f.id, f.name]))
    const relationships: TableRelationship[] = (designerLayout as { relationships?: TableRelationship[] } | undefined)?.relationships ?? []
    const m: Record<string, string> = {}
    for (const r of relationships) {
      if (r.from_field_id && r.to_table_id) {
        const n = nameById.get(r.from_field_id); if (n) m[n] = r.to_table_id
      }
      if (r.to_field_id && r.from_table_id) {
        const n = nameById.get(r.to_field_id); if (n) m[n] = r.from_table_id
      }
    }
    return m
  }, [reportTableInfo, designerLayout])

  if (reportLoading || dataLoading) {
    return <p className="text-sm text-muted-foreground text-center py-6">Loading…</p>
  }

  if (isError || !reportData) {
    return <WidgetError message="Couldn't load this report" hint="The source may have been deleted or renamed." />
  }

  if (reportData.total === 0 && !search) {
    return <WidgetEmpty message="No records yet" hint="Rows added to the source table show up here." />
  }

  const totalPages = Math.max(1, Math.ceil(reportData.total / pageSize))
  const groupByCol = reportCfg.group_by ?? reportData.columns[0] ?? ''
  const chartType = (reportCfg.chart_type as 'bar' | 'line' | 'pie') ?? 'bar'

  // Chart report — render the shared chart (no pagination for charts).
  if (report?.report_type === 'chart' && groupByCol) {
    return <ChartReport data={reportData} groupByCol={groupByCol} chartType={chartType} compact />
  }

  // Table / summary report — render inside the widget shell (search + pagination).
  const isSummary = report?.report_type === 'summary' && groupByCol
  const body = isSummary
    ? <SummaryReport data={reportData} groupByCol={groupByCol} />
    : (
      <TableReport
        data={reportData}
        visibleColumns={reportCfg.columns?.length ? reportCfg.columns : undefined}
        columnOverrides={reportCfg.column_overrides}
        rowColorCoding={reportCfg.row_color_coding}
        fieldByName={fieldByName}
        orgId={orgId}
        relatedTableByColName={relatedTableByColName}
        onOpenForm={(formId, recordId) => setFormPopup({ formId, recordId })}
        showFilters={showFilters}
        density="compact"
        minRows={pageSize}
      />
    )

  return (
    <div className="flex flex-col gap-2">
      <ReportSearchBar
        onSearch={(term) => { setSearch(term); setPage(0) }}
        showFilters={showFilters}
        onToggleFilters={isSummary ? undefined : () => setShowFilters((v) => !v)}
        density="compact"
      />

      {body}

      <div className="flex items-center justify-between px-1 pt-1 border-t border-border">
        <span className="text-xs text-muted-foreground">
          {reportData.total === 0
            ? '0 records'
            : `${offset + 1}–${Math.min(offset + pageSize, reportData.total)} of ${reportData.total}`}
        </span>
        {showPagination && (
          <div className="flex items-center gap-1">
            <button
              onClick={() => setPage((p) => p - 1)}
              disabled={page === 0}
              className="p-1 rounded text-muted-foreground hover:text-foreground disabled:opacity-30 disabled:cursor-default transition-colors"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
            </button>
            <span className="text-xs text-muted-foreground px-1">{page + 1} / {totalPages}</span>
            <button
              onClick={() => setPage((p) => p + 1)}
              disabled={page >= totalPages - 1}
              className="p-1 rounded text-muted-foreground hover:text-foreground disabled:opacity-30 disabled:cursor-default transition-colors"
            >
              <ChevronRight className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {formPopup && report?.table_id && (
        <FormPopupModal
          formId={formPopup.formId}
          tableId={report.table_id}
          recordId={formPopup.recordId}
          orgId={orgId}
          appId={appId}
          onClose={() => setFormPopup(null)}
          onSuccess={() => {
            qc.invalidateQueries({ queryKey: ['report-data', widget.source_id] })
            setFormPopup(null)
          }}
        />
      )}
    </div>
  )
}

// ── Inline table widget ──────────────────────────────────────────────────────


function FieldTypeIconWidget({ type }: { type: string }) {
  const cls = 'h-3 w-3 shrink-0'
  switch (type) {
    case 'number': return <Hash className={cls} />
    case 'date': return <Calendar className={cls} />
    case 'datetime': return <Clock className={cls} />
    case 'boolean': return <ToggleLeft className={cls} />
    case 'email': return <Mail className={cls} />
    case 'url': return <Link className={cls} />
    case 'select': case 'multi_select': return <List className={cls} />
    case 'file': return <Paperclip className={cls} />
    case 'phone': return <Phone className={cls} />
    case 'rich_text': case 'text': return <AlignLeft className={cls} />
    default: return <AlignLeft className={cls} />
  }
}


// Inline rendering for a DataGrid widget — embeds the full DataGridViewPage
// component (search, filter, columns, saved views, default-view auto-apply,
// import, export, refresh, pagination, add record, bulk select, save modes,
// resize, drag-reorder, inline edit, linked-form cells …) inside the widget
// container. Same render path is used here, on the standalone /data-grids
// route, and inside the Published Portal so behavior stays identical
// across all three contexts.
function InlineSectionWidget({ orgId, appId, widget, autoHeight }: { orgId: string; appId: string; widget: WidgetDef; autoHeight?: boolean }) {
  const sectionId = (widget.config as { section_id?: string } | undefined)?.section_id
  // In auto-height mode the frame carries an explicit pixel height reported by
  // the page, so nothing above it may claim the height first: `flex-1` would
  // reset the flex basis to 0 and `h-full` would resolve against a parent that
  // is itself content-sized. In fixed mode the old fill-the-box classes stay.
  const fitClass = autoHeight ? 'flex flex-col' : 'flex flex-col flex-1 min-h-0'
  // Auto-height: 120px is only a placeholder until the section measures
  // itself; the frame then takes the content's height (CustomPageFrame).
  const frameClass = autoHeight
    ? 'w-full min-h-[120px] border-0 bg-background'
    : 'w-full h-full flex-1 border-0 bg-background'
  const publishedSections = useContext(PublishedSectionsContext)
  // In the published portal we have the frozen snapshot — render that and do NOT
  // hit the live section API (which would leak unpublished draft edits).
  const inPortal = publishedSections !== null

  // Route `Pike.navigate()` from inside a section through the host. Without
  // this the frame uses its own fallback, which targets the authenticated
  // builder URL — right in the designer, but in the portal it drops the viewer
  // out of /published/... and into the page builder. Null in the designer, which
  // is exactly when the built-in fallback is the correct behavior.
  const portalNav = useContext(PortalNavContext)
  const navProps = portalNav ?? {}

  // A section inherits its HOST PAGE's navigation params, so a grid drilling in
  // with `?record=` reaches the section's Pike.params() exactly as it reaches a
  // full custom page. Read from the URL rather than taking a prop: both hosts
  // (this page and the portal) derive their own params from the URL with this
  // same helper and both render inside the router, so reading it here can't
  // drift from what they pass their page-level frames.
  //
  // The frame is a null-origin sandbox, so this is the ONLY way a section can
  // learn the record id — it cannot read the parent URL for itself.
  const location = useLocation()
  const params = useMemo(
    () => pageParamsFromUrl(new URLSearchParams(location.search)),
    [location.search],
  )

  const { data: section, isLoading, isError } = useQuery({
    queryKey: ['section', sectionId],
    queryFn: () => sectionsApi.get(orgId, appId, sectionId!),
    enabled: !!sectionId && !inPortal,
    staleTime: 60_000,
  })

  if (!sectionId) {
    return <WidgetEmpty icon={Layers} message="No section selected" hint="Open the page builder and pick a section for this widget." />
  }

  if (inPortal) {
    // Snapshot keys missing this id → section was added/not published in this
    // version, or has no published content yet.
    if (!(sectionId in publishedSections!)) {
      return <WidgetEmpty icon={Layers} message="This section hasn't been published yet" hint="Publish the app again to include it." />
    }
    const content = publishedSections![sectionId] ?? null
    return (
      <div className={fitClass}>
        <CustomPageFrame content={content} orgId={orgId} appId={appId} title={widget.title} className={frameClass} params={params} targetId={sectionId} autoHeight={autoHeight} {...navProps} />
      </div>
    )
  }

  if (isLoading) {
    return <p className="text-xs text-muted-foreground italic p-4">Loading section…</p>
  }
  // Deleted/inaccessible section → graceful placeholder rather than a blank box.
  if (isError || !section) {
    return <WidgetError message="This section is no longer available" hint="It may have been deleted, or you may not have access to it." />
  }
  // Authoring views: prefer published content, fall back to draft so the page
  // builder/preview isn't empty before the first publish.
  const content = section.published_content ?? section.content ?? null
  return (
    <div className={fitClass}>
      <CustomPageFrame content={content} orgId={orgId} appId={appId} title={section.name} className={frameClass} params={params} targetId={section.id} autoHeight={autoHeight} {...navProps} />
    </div>
  )
}

function InlineDataGridWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const gridId = widget.source_id
  // Master-detail: with config.record_page_id set (create_record_page does
  // this), each row gets an "open record" gutter button that opens that page
  // with ?record=<row id>.
  const openRecord = useOpenRecord(orgId, appId, widget.config?.record_page_id)

  // The grid's own source table, so a chart cross-filter on the same table can
  // be pushed down. Shares DataGridViewPage's query key — no extra request.
  const { data: grid } = useQuery({
    queryKey: ['data-grid', gridId],
    queryFn: () => dataGridsApi.get(gridId!),
    enabled: !!gridId,
  })
  const crossFilters = useCrossFilterFor(grid?.table_id, widget.id)

  if (!gridId) {
    return <WidgetEmpty icon={Columns3} message="No data grid selected" hint="Open the page builder and pick a grid for this widget." />
  }
  // h-full + flex-1 so the embedded view inherits whatever height the
  // widget card gave us (520px for `auto`, viewport-based for the
  // explicit `row_height` presets). p-4 mirrors the spacing the other
  // widgets get from their default wrapper. DataGrid widgets always
  // suppress the bulky title block — the grid renders a compact name +
  // action buttons row internally, which is plenty given the widget is
  // already inside a bordered card on the page.
  return (
    <div className="flex flex-col flex-1 min-h-0 p-4">
      <DataGridViewPage
        gridId={gridId}
        orgId={orgId}
        appId={appId}
        embedded
        hideHeader
        onOpenRecord={openRecord}
        externalFilters={crossFilters}
      />
    </div>
  )
}


function InlineTableWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const qc = useQueryClient()
  const cfg: WidgetConfig = widget.config ?? {}
  const viewType = cfg.view_type ?? 'grid'
  const [pageSize, setPageSize] = useState(cfg.page_size ?? 10)
  const showPagination = cfg.show_pagination ?? true

  const [page, setPage] = useState(1)
  const [search, setSearch] = useState('')
  const [searchInput, setSearchInput] = useState('')
  const [sortCol, setSortCol] = useState<string | null>(null)
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')
  const [editingCell, setEditingCell] = useState<{ rowId: string; col: string } | null>(null)
  const [editValue, setEditValue] = useState('')
  const [cellError, setCellError] = useState<string | null>(null)
  // Cell whose full content is being shown in a popup. Set by clicking the
  // expand affordance that appears on truncated cells. `save` is only set
  // for plain-text editable cells — pickers, files, formulas, and read-only
  // fields open as view-only.
  const [viewCell, setViewCell] = useState<{ title: string; value: unknown; save?: (v: string) => void } | null>(null)
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string } | null>(null)
  const [addingRow, setAddingRow] = useState(false)
  const [newRowValues, setNewRowValues] = useState<Record<string, string>>({})
  // Logged-in user id so {{current_user}} default tokens resolve correctly
  // when starting an inline add-row. Null when unauthenticated.
  const currentUserForRow = useAuthStore((s) => s.user)
  const [colFilters, setColFilters] = useState<Record<string, string>>({})
  const [hiddenCols, setHiddenCols] = useState<Set<string>>(new Set())
  // Column order saved-views can override. Field IDs (not names). Empty array
  // means "use the server's natural order".
  const [colOrder, setColOrder] = useState<string[]>([])
  const [showColPicker, setShowColPicker] = useState(false)
  const [colPickerPos, setColPickerPos] = useState<{ top: number; right: number } | null>(null)
  const colPickerBtnRef = useRef<HTMLButtonElement>(null)
  const [showFilterRow, setShowFilterRow] = useState(false)
  const [showSaveView, setShowSaveView] = useState(false)
  const [saveViewName, setSaveViewName] = useState('')
  const [showImport, setShowImport] = useState(false)
  const [importFile, setImportFile] = useState<File | null>(null)
  const [importUniqueFields, setImportUniqueFields] = useState<Set<string>>(new Set())
  const [importError, setImportError] = useState<string | null>(null)
  const [importResult, setImportResult] = useState<{ created: number; updated: number } | null>(null)
  const importFileRef = useRef<HTMLInputElement>(null)
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  const { data: savedViews = [] } = useQuery<TableSavedView[]>({
    queryKey: ['saved-views', widget.source_id],
    queryFn: () => savedViewsApi.list(widget.source_id),
    enabled: !!widget.source_id,
    staleTime: 30_000,
  })

  const createViewMutation = useMutation({
    mutationFn: (name: string) =>
      savedViewsApi.create(widget.source_id, {
        name,
        config: {
          view_type: 'grid',
          filters: colFilters,
          sort_col: sortCol,
          sort_dir: sortDir,
          hidden_cols: Array.from(hiddenCols),
          col_order: colOrder.length > 0 ? colOrder : undefined,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['saved-views', widget.source_id] })
      setSaveViewName('')
      setShowSaveView(false)
    },
  })

  const deleteViewMutation = useMutation({
    mutationFn: (id: string) => savedViewsApi.delete(widget.source_id, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['saved-views', widget.source_id] }),
  })

  const { data: tableInfo } = useQuery({
    queryKey: ['table', widget.source_id],
    queryFn: () => tablesApi.get(orgId, widget.source_id),
    staleTime: 60_000,
    enabled: !!widget.source_id,

    // Link columns render like native user / lookup / relation columns.
    select: renderedTable,
  })

  const isOnline = useOnlineStatus()
  const scopeChain = useScopeChain(tableInfo, orgId)
  // Chart cross-filter for this table, ANDed server-side with everything else.
  const crossFilters = useCrossFilterFor(widget.source_id, widget.id)
  const crossKey = JSON.stringify(crossFilters)
  const recordsKey = useMemo(
    () => ['records', widget.source_id, page, pageSize, search, sortCol, sortDir, scopeChain, crossKey],
    [widget.source_id, page, pageSize, search, sortCol, sortDir, scopeChain, crossKey],
  )
  const { data: recordsData, isLoading, isError } = useQuery({
    queryKey: recordsKey,
    queryFn: async () => {
      // OFFLINE: resolve the page from the cached corpus (client-side filter/
      // sort/paginate) instead of hitting the unreachable server. Note the
      // global scope_chain filter can't be applied offline — the corpus is the
      // unscoped table; offline reads ignore the global filter.
      if (!isOnline) {
        const corpus = qc.getQueryData<Record<string, unknown>[]>(corpusQueryKey(widget.source_id))
          ?? await tablesApi.listAllRecords(orgId, widget.source_id, CORPUS_LIMIT)
        // The offline resolver takes one LIKE column, so the cross-filter is
        // applied to the corpus up front and the page resolved from what's left.
        return resolveRecords(applyColumnFilters(corpus, crossFilters), {
          page, page_size: pageSize, search: search || undefined,
          sort_col: sortCol ?? undefined, sort_dir: sortDir,
        })
      }
      return tablesApi.listRecords(orgId, widget.source_id, {
        page, page_size: pageSize,
        search: search || undefined,
        sort_col: sortCol ?? undefined,
        sort_dir: sortDir,
        scope_chain: scopeChain ?? undefined,
        filters: crossFilters.length ? crossFilters : undefined,
      })
    },
    enabled: !!widget.source_id && viewType === 'grid',
    staleTime: 15_000,
    ...useAutoRefresh(),
  })


  const doUpdate = useCallback((id: string, data: Record<string, unknown>) => {
    // Network-first; queues to the outbox + patches the corpus when offline.
    offlineUpdateRecord(qc, orgId, widget.source_id, id, data)
      .then(({ record, queued }) => {
        // Patch the visible page in-place so the edited row keeps its position.
        qc.setQueryData<{ items: Record<string, unknown>[]; total: number }>(recordsKey, (old) => {
          if (!old) return old
          return {
            ...old,
            items: old.items.map((item) => ((item['id'] as string) === id ? { ...item, ...record } : item)),
          }
        })
        setCellError(null)
        if (queued) toast({ title: 'Saved offline', description: 'Will sync when you reconnect.' })
      })
      .catch((err: unknown) => {
        const e = err as { message?: string; fieldErrors?: Record<string, string> }
        const firstMsg = Object.values(e.fieldErrors ?? {})[0] ?? e.message ?? 'Failed to save.'
        setCellError(firstMsg)
      })
  }, [qc, orgId, widget.source_id, recordsKey])

  const createRecordOffline = useCallback((data: Record<string, unknown>) => {
    offlineCreateRecord(qc, orgId, widget.source_id, data)
      .then(({ queued }) => {
        qc.invalidateQueries({ queryKey: ['records', widget.source_id] })
        setAddingRow(false)
        setNewRowValues({})
        if (queued) toast({ title: 'Saved offline', description: 'Will sync when you reconnect.' })
      })
      .catch(() => setCellError('Failed to save.'))
  }, [qc, orgId, widget.source_id])

  const deleteRecordOffline = useCallback((id: string) => {
    offlineDeleteRecord(qc, orgId, widget.source_id, id)
      .then(({ queued }) => {
        qc.invalidateQueries({ queryKey: ['records', widget.source_id] })
        if (queued) toast({ title: 'Deleted offline', description: 'Will sync when you reconnect.' })
      })
      .catch(() => setCellError('Failed to delete.'))
  }, [qc, orgId, widget.source_id])

  const [selectedRows, setSelectedRows] = useState<Set<string>>(new Set())

  const toggleRow = useCallback((id: string) => {
    setSelectedRows(prev => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }, [])

  const hiddenColsInitialized = useRef(false)
  const defaultViewApplied = useRef(false)

  const allFields = useMemo(() => tableInfo?.fields ?? [], [tableInfo])
  // Apply col_order (field IDs) on top of server's natural ordering; any field
  // not in col_order falls through in its natural slot. Then drop hidden cols.
  const orderedFields = useMemo(() => {
    if (colOrder.length === 0) return allFields
    const byId = new Map(allFields.map((f) => [f.id, f]))
    const seen = new Set<string>()
    const out: typeof allFields = []
    for (const id of colOrder) {
      const f = byId.get(id)
      if (f) { out.push(f); seen.add(id) }
    }
    for (const f of allFields) {
      if (!seen.has(f.id)) out.push(f)
    }
    return out
  }, [allFields, colOrder])
  const fields = orderedFields.filter((f) => !hiddenCols.has(f.name))

  // Open the inline Add-row strip and pre-fill any field-level defaults
  // ({{today}}, {{now}}, {{current_user}}, literals like "draft" or "Wood").
  // Without this, defaults configured in the schema look broken to end users —
  // they expect to see the value before they save, not only after server-side
  // create_record back-fills it.
  const startAddRow = () => {
    const seed: Record<string, string> = {}
    for (const f of allFields) {
      if (!f.default_value) continue
      if (f.is_system || f.is_primary_key || (f as { is_readonly?: boolean }).is_readonly) continue
      const resolved = resolveDefaultValue(f.default_value, { currentUser: currentUserForRow })
      if (resolved != null && resolved !== '') seed[f.name] = resolved
    }
    setNewRowValues(seed)
    setAddingRow(true)
  }

  const loadView = (cfg: SavedViewConfig) => {
    setHiddenCols(new Set(cfg.hidden_cols ?? []))
    setColFilters(legacyFilterDict(cfg.filters))
    setSortCol(cfg.sort_col ?? null)
    setSortDir(cfg.sort_dir ?? 'asc')
    if (cfg.col_order && cfg.col_order.length > 0) {
      setColOrder(cfg.col_order)
    } else {
      // Reset to server's natural order when the view doesn't specify one,
      // otherwise switching from a view-with-order to a view-without-order
      // would leave stale column order in place.
      setColOrder([])
    }
    setPage(1)
    setShowSaveView(false)
  }

  // Wait until BOTH tableInfo and savedViews have resolved before initialising
  // hidden columns. Previously this fired as soon as tableInfo arrived, which
  // raced with the saved-views fetch — the system-fields fallback briefly
  // applied and `hiddenColsInitialized` flipped to true, so col_order from
  // the default view never landed.
  useEffect(() => {
    if (!tableInfo || hiddenColsInitialized.current) return
    // `savedViews` is the React-Query cache default `[]` while pending. We
    // can only distinguish "no views" from "still loading" if we wait until
    // tableInfo arrives AND react-query has had a chance to populate.
    // Simplest reliable signal: hold off until savedViews is non-empty OR
    // until tableInfo has been stable for one tick with an empty list.
    if (savedViews.length === 0) {
      // Defer one microtask — if savedViews is still empty next render after
      // tableInfo settled, treat that as "no saved views" and apply fallback.
      const handle = setTimeout(() => {
        if (hiddenColsInitialized.current || savedViews.length > 0) return
        hiddenColsInitialized.current = true
        const defaultHidden = tableInfo.fields
          .filter((f) => f.is_system || f.is_primary_key)
          .map((f) => f.name)
        if (defaultHidden.length) setHiddenCols(new Set(defaultHidden))
      }, 50)
      return () => clearTimeout(handle)
    }

    hiddenColsInitialized.current = true
    const def = savedViews.find((v) => v.is_default)
    if (def) {
      defaultViewApplied.current = true
      // One-shot initializer, guarded by hiddenColsInitialized — applies the
      // default saved view exactly once when tableInfo + savedViews resolve.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      loadView(def.config)
    } else {
      const defaultHidden = tableInfo.fields
        .filter((f) => f.is_system || f.is_primary_key)
        .map((f) => f.name)
      if (defaultHidden.length) setHiddenCols(new Set(defaultHidden))
    }
  }, [tableInfo, savedViews])

  const exportMutation = useMutation({
    mutationFn: () => tablesApi.exportExcel(orgId, widget.source_id),
    onSuccess: (blob) => {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a'); a.href = url; a.download = `${widget.title}.xlsx`; a.click(); URL.revokeObjectURL(url)
    },
  })

  const importMutation = useMutation({
    mutationFn: () => tablesApi.importExcel(orgId, widget.source_id, importFile!, Array.from(importUniqueFields)),
    onSuccess: (result) => {
      qc.invalidateQueries({ queryKey: ['records', widget.source_id] })
      setImportResult(result)
      setImportFile(null)
    },
    onError: () => setImportError('Import failed. Check the file is a valid .xlsx and column names match table fields.'),
  })

  const handleExcelFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; if (!file) return
    if (!file.name.endsWith('.xlsx') && !file.name.endsWith('.xls')) {
      setImportError('Please select an Excel file (.xlsx)')
      return
    }
    setImportFile(file); setImportError(null); setImportResult(null)
  }

  const toggleUniqueField = (name: string) => {
    setImportUniqueFields(prev => { const next = new Set(prev); if (next.has(name)) next.delete(name); else next.add(name); return next })
  }

  const rows = useMemo(() => recordsData?.items ?? [], [recordsData])
  const total = recordsData?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / pageSize))

  const allOnPageSelected = rows.length > 0 && rows.every(r => selectedRows.has(String(r['id'])))

  const toggleAllOnPage = useCallback(() => {
    setSelectedRows(prev => {
      const next = new Set(prev)
      if (allOnPageSelected) {
        rows.forEach(r => next.delete(String(r['id'])))
      } else {
        rows.forEach(r => next.add(String(r['id'])))
      }
      return next
    })
  }, [allOnPageSelected, rows])

  const bulkDeleteMutation = useMutation({
    mutationFn: (ids: string[]) => Promise.all(ids.map(id => tablesApi.deleteRecord(orgId, widget.source_id, id))),
    onSuccess: () => {
      setSelectedRows(new Set())
      qc.invalidateQueries({ queryKey: ['records', widget.source_id] })
    },
  })

  const activeColFilters = Object.entries(colFilters).filter(([, v]) => v.trim() !== '')
  const displayRows = activeColFilters.length > 0
    ? rows.filter((row) =>
        activeColFilters.every(([col, val]) =>
          String(row[col] ?? '').toLowerCase().includes(val.toLowerCase()),
        ),
      )
    : rows

  const handleSearch = (val: string) => {
    setSearchInput(val)
    if (debounceRef.current) clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => { setSearch(val.trim()); setPage(1) }, 350)
  }

  const handleSort = (col: string) => {
    if (sortCol === col) {
      if (sortDir === 'asc') setSortDir('desc')
      else { setSortCol(null); setSortDir('asc') }
    } else {
      setSortCol(col); setSortDir('asc')
    }
    setPage(1)
  }

  const startEdit = (rowId: string, col: string, currentVal: unknown, ft?: string) => {
    setEditingCell({ rowId, col })
    const s = currentVal != null ? String(currentVal) : ''
    if (ft === 'date') {
      setEditValue(s.includes('T') ? s.split('T')[0] : s)
    } else if (ft === 'datetime' || ft === 'timestamp') {
      const iso = s.endsWith('Z') || s.includes('+') ? s : s + 'Z'
      const d = new Date(iso)
      if (!isNaN(d.getTime())) {
        const pad = (n: number) => String(n).padStart(2, '0')
        setEditValue(`${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`)
      } else {
        setEditValue(s)
      }
    } else {
      setEditValue(s)
    }
  }

  const commitEdit = () => {
    if (!editingCell) return
    doUpdate(editingCell.rowId, { [editingCell.col]: editValue })
    setEditingCell(null)
  }

  if (isLoading) return <p className="text-sm text-muted-foreground text-center py-6">Loading…</p>
  if (isError) return <p className="text-xs text-destructive text-center py-6">Failed to load table data.</p>

  return (
    <div className="flex flex-col gap-2">
      {cellError && (
        <div className="flex items-center gap-2 px-3 py-2 rounded bg-destructive/10 border border-destructive/30 text-xs text-destructive">
          <AlertCircle className="h-3.5 w-3.5 shrink-0" />
          <span className="flex-1">{cellError}</span>
          <button onClick={() => setCellError(null)}><X className="h-3 w-3" /></button>
        </div>
      )}
      {/* Toolbar */}
      <div className="flex items-center gap-1.5 flex-wrap">
        {/* Search */}
        <div className="relative flex-1 min-w-[120px]">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground pointer-events-none" />
          <input
            type="text"
            value={searchInput}
            onChange={(e) => handleSearch(e.target.value)}
            placeholder="Search…"
            className="w-full pl-7 pr-7 h-7 text-xs rounded-md border border-input bg-transparent text-foreground placeholder:text-muted-foreground focus:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          />
          {searchInput && (
            <button
              onClick={() => { setSearchInput(''); setSearch(''); setPage(1) }}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
            >
              <X className="h-3 w-3" />
            </button>
          )}
        </div>

        {/* Filter toggle */}
        <button
          onClick={() => setShowFilterRow((v) => !v)}
          title="Toggle column filters"
          className={cn(
            'flex items-center gap-1 h-7 px-2 text-xs rounded-md border transition-colors',
            showFilterRow || Object.values(colFilters).some(Boolean)
              ? 'border-primary/50 bg-primary/10 text-primary'
              : 'border-border bg-surface text-muted-foreground hover:text-foreground',
          )}
        >
          <Filter className="h-3 w-3" />
          {Object.values(colFilters).filter(Boolean).length > 0 && (
            <span className="text-[10px] font-semibold">{Object.values(colFilters).filter(Boolean).length}</span>
          )}
        </button>

        {/* Column picker */}
        <div className="relative">
          <button
            ref={colPickerBtnRef}
            onClick={() => {
              if (!showColPicker && colPickerBtnRef.current) {
                const r = colPickerBtnRef.current.getBoundingClientRect()
                setColPickerPos({ top: r.bottom + 4, right: window.innerWidth - r.right })
              }
              setShowColPicker((v) => !v)
            }}
            title="Show/hide columns"
            className={cn(
              'flex items-center gap-1 h-7 px-2 text-xs rounded-md border transition-colors',
              showColPicker || hiddenCols.size > 0
                ? 'border-primary/50 bg-primary/10 text-primary'
                : 'border-border bg-surface text-muted-foreground hover:text-foreground',
            )}
          >
            <Columns3 className="h-3 w-3" />
            {hiddenCols.size > 0 && <span className="text-[10px] font-semibold">{allFields.length - hiddenCols.size}/{allFields.length}</span>}
          </button>
          {showColPicker && colPickerPos && (
            <>
              <div className="fixed inset-0 z-[60]" onClick={() => setShowColPicker(false)} />
              <div
                className="fixed z-[70] w-44 rounded-md border border-border bg-surface shadow-lg p-2 flex flex-col gap-0.5 max-h-64 overflow-y-auto"
                style={{ top: colPickerPos.top, right: colPickerPos.right }}
              >
                {allFields.map((f) => (
                  <label key={f.name} className="flex items-center gap-2 px-1.5 py-1 rounded text-xs cursor-pointer hover:bg-muted/40 text-foreground">
                    <input
                      type="checkbox"
                      checked={!hiddenCols.has(f.name)}
                      onChange={() => setHiddenCols((prev) => {
                        const next = new Set(prev)
                        if (next.has(f.name)) next.delete(f.name)
                        else next.add(f.name)
                        return next
                      })}
                      className="accent-primary"
                    />
                    {f.label || f.name.replace(/_/g, ' ')}
                  </label>
                ))}
              </div>
            </>
          )}
        </div>

        {/* Save view */}
        <div className="relative">
          <button
            onClick={() => setShowSaveView((v) => !v)}
            title="Saved views"
            className="flex items-center gap-1 h-7 px-2 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground transition-colors"
          >
            <BookmarkCheck className="h-3 w-3" />
            {savedViews.length > 0 && <span className="text-[10px] font-semibold">{savedViews.length}</span>}
          </button>
          {showSaveView && (
            <>
              <div className="fixed inset-0 z-10" onClick={() => setShowSaveView(false)} />
              <div className="absolute top-8 right-0 z-20 w-52 rounded-md border border-border bg-surface shadow-lg p-2 flex flex-col gap-1">
                {savedViews.length === 0 && (
                  <p className="text-[11px] text-muted-foreground px-2 py-1">No saved views yet.</p>
                )}
                {savedViews.map((v) => (
                  <div key={v.id} className="group/sv flex items-center gap-1 rounded hover:bg-muted/40">
                    <button
                      onClick={() => loadView(v.config as SavedViewConfig)}
                      className="flex-1 flex items-center gap-1.5 px-2 py-1.5 text-xs text-foreground text-left"
                    >
                      <BookmarkCheck className="h-3 w-3 text-muted-foreground shrink-0" />
                      {v.name}
                    </button>
                    <button
                      onClick={(e) => { e.stopPropagation(); deleteViewMutation.mutate(v.id) }}
                      className="opacity-0 group-hover/sv:opacity-100 p-1 mr-1 text-muted-foreground/50 hover:text-destructive transition-colors"
                      title="Delete view"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))}
                <div className="flex items-center gap-1 pt-1 border-t border-border mt-0.5">
                  <input
                    autoFocus
                    value={saveViewName}
                    onChange={(e) => setSaveViewName(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') createViewMutation.mutate(saveViewName) }}
                    placeholder="Save current view…"
                    className="flex-1 h-6 px-2 text-xs rounded border border-input bg-background text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
                  />
                  <button
                    onClick={() => createViewMutation.mutate(saveViewName)}
                    disabled={!saveViewName.trim() || createViewMutation.isPending}
                    className="p-1 text-primary hover:text-primary/80 disabled:opacity-40"
                  >
                    <Save className="h-3 w-3" />
                  </button>
                </div>
              </div>
            </>
          )}
        </div>

        {/* Export / Import Excel */}
        <button
          onClick={() => exportMutation.mutate()}
          title="Export Excel"
          disabled={exportMutation.isPending}
          className="flex items-center gap-1 h-7 px-2 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground transition-colors disabled:opacity-50"
        >
          <Download className="h-3 w-3" />
        </button>
        <button
          onClick={() => { setShowImport(true); setImportFile(null); setImportUniqueFields(new Set()); setImportError(null); setImportResult(null) }}
          title="Import Excel"
          className="flex items-center gap-1 h-7 px-2 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground transition-colors"
        >
          <Upload className="h-3 w-3" />
        </button>

      </div>

      {/* Grid */}
      <div className="rounded-lg border border-border overflow-auto bg-card">
        <table className="text-sm" style={{ tableLayout: 'fixed', width: 'max-content', minWidth: '100%' }}>
          <thead className="sticky top-0 z-10">
            <tr className="border-b border-border">
              <th className="bg-muted/90 backdrop-blur-sm" style={{ width: 36, minWidth: 36 }}>
                <div className="flex items-center justify-center">
                  <input
                    type="checkbox"
                    checked={allOnPageSelected}
                    onChange={toggleAllOnPage}
                    className="h-3.5 w-3.5 rounded border-border accent-primary cursor-pointer"
                    title="Select all on this page"
                  />
                </div>
              </th>
              {fields.map((f) => (
                <th key={f.name} className="py-0 text-left font-medium text-muted-foreground whitespace-nowrap bg-muted/90 backdrop-blur-sm" style={{ minWidth: 140 }}>
                  <button
                    onClick={() => f.field_type !== 'formula' && handleSort(f.name)}
                    className="flex items-center gap-1.5 px-3 py-2 w-full hover:text-foreground transition-colors group/sort select-none"
                  >
                    <span className="text-muted-foreground/40 shrink-0">
                      {f.field_type === 'formula'
                        ? <span className="text-primary/70 font-mono text-xs">ƒx</span>
                        : <FieldTypeIconWidget type={f.field_type} />}
                    </span>
                    <span className="truncate text-xs font-medium">{f.label || f.name.replace(/_/g, ' ')}</span>
                    {sortCol === f.name
                      ? (sortDir === 'asc' ? <ArrowUp className="h-3 w-3 text-primary shrink-0" /> : <ArrowDown className="h-3 w-3 text-primary shrink-0" />)
                      : <ChevronsUpDown className="h-3 w-3 shrink-0 opacity-0 group-hover/sort:opacity-40" />}
                  </button>
                </th>
              ))}
              <th className="bg-muted/90 backdrop-blur-sm" style={{ width: 40, minWidth: 40 }} />
            </tr>
            {showFilterRow && (
              <tr className="border-b border-border/50 bg-background/80">
                <td style={{ width: 36 }} />
                {fields.map((f) => (
                  <td key={f.name} className="px-1.5 py-1" style={{ minWidth: 140 }}>
                    <div className="relative">
                      <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground/40 pointer-events-none" />
                      <input
                        type="text"
                        value={colFilters[f.name] ?? ''}
                        onChange={(e) => {
                          const val = e.target.value
                          setColFilters(val ? { ...colFilters, [f.name]: val } : Object.fromEntries(Object.entries(colFilters).filter(([k]) => k !== f.name)))
                          setPage(1)
                        }}
                        placeholder={`Filter ${f.name}…`}
                        className={cn(
                          'h-6 w-full pl-6 pr-1 text-xs bg-transparent border rounded text-foreground placeholder:text-muted-foreground/50 focus:outline-none focus:ring-1 focus:ring-primary',
                          colFilters[f.name] ? 'border-warning/60 bg-warning/5' : 'border-border/60',
                        )}
                      />
                    </div>
                  </td>
                ))}
                <td style={{ width: 40 }}>
                  {activeColFilters.length > 0 && (
                    <button onClick={() => { setColFilters({}); setPage(1) }} title="Clear filters" className="p-1 text-muted-foreground/40 hover:text-destructive">
                      <X className="h-3 w-3" />
                    </button>
                  )}
                </td>
              </tr>
            )}
          </thead>
          <tbody>
            {displayRows.map((row) => {
              const rowId = String(row['id'])
              const isSelected = selectedRows.has(rowId)
              return (
              <tr key={rowId} className={cn('border-b border-border/50 hover:bg-muted/30 group/row', isSelected && 'bg-primary/5')}>
                <td style={{ width: 36 }} className="px-0 text-center">
                  <div className="flex items-center justify-center">
                    <input
                      type="checkbox"
                      checked={isSelected}
                      onChange={() => toggleRow(rowId)}
                      className="h-3.5 w-3.5 rounded border-border accent-primary cursor-pointer"
                    />
                  </div>
                </td>
                {fields.map((f) => {
                  const isFormula = f.field_type === 'formula'
                  const isUser = f.field_type === 'user'
                  const isRelation = f.field_type === 'relation' && !!f.related_table_id
                  const isLookup = f.field_type === 'lookup' && !!f.formula
                  const isFile = f.field_type === 'file'
                  const isSvg = f.field_type === 'svg'
                  const isReadOnly = isFormula || f.is_system || f.is_primary_key || !!f.is_readonly || f.field_type === 'sequence'
                  const isEditing = !isReadOnly && editingCell?.rowId === String(row['id']) && editingCell?.col === f.name
                  return (
                    <td
                      key={f.name}
                      style={{ minWidth: 140, maxWidth: 260 }}
                      className={cn(
                        'px-3 py-1.5 text-foreground text-xs overflow-hidden whitespace-nowrap',
                        !isReadOnly && !isEditing && 'cursor-pointer hover:bg-primary/5',
                        isEditing && 'p-0',
                        isFormula && 'bg-primary/[0.03]',
                        (f.is_system || f.is_primary_key) && 'text-muted-foreground/70',
                        'group/cell',
                      )}
                      onDoubleClick={() => !isReadOnly && startEdit(String(row['id']), f.name, row[f.name], f.field_type)}
                    >
                      {isFormula ? (
                        <div className="flex items-center gap-1 min-w-0">
                          <span className={cn('flex-1 truncate min-w-0 text-primary/80', (row[f.name] == null || row[f.name] === '') && 'text-muted-foreground/30 italic')}>
                            {row[f.name] != null && row[f.name] !== ''
                              ? renderCellDisplay(row[f.name], f.result_format ?? undefined)
                              : '—'}
                          </span>
                          {row[f.name] != null && row[f.name] !== '' && (
                            <button
                              type="button"
                              onClick={(e) => { e.stopPropagation(); setViewCell({ title: f.name, value: row[f.name] }) }}
                              className="opacity-0 group-hover/cell:opacity-100 text-muted-foreground hover:text-foreground shrink-0"
                              title="View full content"
                            >
                              <Maximize2 className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      ) : isUser && isEditing ? (
                        <UserPickerCell
                          orgId={orgId}
                          value={String(row[f.name] ?? '')}
                          autoFocus
                          onCommit={(id) => {
                            doUpdate(editingCell!.rowId, { [editingCell!.col]: id || null })
                            setEditingCell(null)
                          }}
                        />
                      ) : isUser ? (
                        <UserDisplay orgId={orgId} userId={String(row[f.name] ?? '')} />
                      ) : isRelation && isEditing ? (
                        <RelationPickerCell
                          orgId={orgId}
                          relatedTableId={f.related_table_id!}
                          value={String(row[f.name] ?? '')}
                          autoFocus
                          onCommit={(id) => {
                            doUpdate(editingCell!.rowId, { [editingCell!.col]: id || null })
                            setEditingCell(null)
                          }}
                        />
                      ) : isRelation ? (
                        <RelationDisplay orgId={orgId} relatedTableId={f.related_table_id!} recordId={String(row[f.name] ?? '')} />
                      ) : isLookup && isEditing ? (
                        <LookupCell
                          value={row[f.name]}
                          lookupId={f.formula!}
                          onSave={(v) => { doUpdate(String(row['id']), { [f.name]: v || null }); setEditingCell(null) }}
                          onBlur={() => setEditingCell(null)}
                        />
                      ) : isLookup ? (
                        <LookupDisplay value={row[f.name]} lookupId={f.formula!} />
                      ) : f.field_type === 'boolean' && !isReadOnly ? (
                        <input
                          type="checkbox"
                          checked={row[f.name] === true || row[f.name] === 'true'}
                          onChange={(e) => doUpdate(String(row['id']), { [f.name]: e.target.checked })}
                          onClick={(e) => e.stopPropagation()}
                          className="h-3.5 w-3.5 rounded cursor-pointer"
                        />
                      ) : isFile ? (
                        <FileCellDisplay
                          value={row[f.name]}
                          onChange={isReadOnly ? undefined : (v) => doUpdate(String(row['id']), { [f.name]: v || null })}
                        />
                      ) : isSvg ? (
                        <SvgCellDisplay
                          value={row[f.name]}
                          onChange={isReadOnly ? undefined : (v) => doUpdate(String(row['id']), { [f.name]: v || null })}
                        />
                      ) : isEditing ? (
                        <input
                          autoFocus
                          type={
                            f.field_type === 'number' ? 'number' :
                            f.field_type === 'date' ? 'date' :
                            ['datetime', 'timestamp'].includes(f.field_type) ? 'datetime-local' :
                            'text'
                          }
                          value={editValue}
                          onChange={(e) => setEditValue(e.target.value)}
                          onBlur={commitEdit}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') commitEdit()
                            if (e.key === 'Escape') setEditingCell(null)
                          }}
                          className="w-full h-full px-3 py-1.5 bg-primary/10 border-0 outline-none ring-1 ring-inset ring-primary text-foreground text-xs"
                        />
                      ) : f.linked_form_id && !isEditing ? (
                        <button
                          type="button"
                          onClick={(e) => { e.stopPropagation(); setFormPopup({ formId: f.linked_form_id!, recordId: String(row['id'] ?? '') }) }}
                          className="text-accent hover:underline text-left w-full truncate text-xs"
                        >
                          {row[f.name] != null && row[f.name] !== ''
                            ? renderCellDisplay(row[f.name], f.field_type)
                            : <span className="italic text-muted-foreground/60">Open form…</span>}
                        </button>
                      ) : (
                        <div className="flex items-center gap-1 min-w-0">
                          <span className={cn('flex-1 truncate min-w-0', (row[f.name] == null || row[f.name] === '') && 'text-muted-foreground/40 italic')}>
                            {row[f.name] != null && row[f.name] !== ''
                              ? renderCellDisplay(row[f.name], f.field_type)
                              : 'empty'}
                          </span>
                          {row[f.name] != null && row[f.name] !== '' && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                setViewCell({
                                  title: f.name,
                                  value: row[f.name],
                                  save: !isReadOnly
                                    ? (v) => doUpdate(String(row['id']), { [f.name]: v || null })
                                    : undefined,
                                })
                              }}
                              className="opacity-0 group-hover/cell:opacity-100 text-muted-foreground hover:text-foreground shrink-0"
                              title={!isReadOnly ? 'View / edit full content' : 'View full content'}
                            >
                              <Maximize2 className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                  )
                })}
                <td style={{ width: 40 }} className="opacity-0 group-hover/row:opacity-100 transition-opacity">
                  <button onClick={() => deleteRecordOffline(rowId)} className="p-1 text-muted-foreground/40 hover:text-destructive transition-colors">
                    <Trash2 className="h-3 w-3" />
                  </button>
                </td>
              </tr>
            )})}

            {/* Inline add row */}
            {addingRow ? (
              <tr className="border-b border-border/50 bg-success/5">
                <td style={{ width: 36 }} />
                {fields.map((f) => (
                  <td key={f.name} className="px-1.5 py-1" style={{ minWidth: 140 }}>
                    {f.field_type === 'formula' || f.is_system || f.is_primary_key ? (
                      <span className="text-xs text-muted-foreground/40 italic px-2">auto</span>
                    ) : f.field_type === 'user' ? (
                      <div className="flex items-center gap-1 min-h-[28px]">
                        {newRowValues[f.name] && <UserDisplay orgId={orgId} userId={newRowValues[f.name]} />}
                        {!newRowValues[f.name] && (
                          <UserPickerCell
                            orgId={orgId}
                            value={newRowValues[f.name] ?? ''}
                            onCommit={(id) => setNewRowValues((p) => ({ ...p, [f.name]: id }))}
                          />
                        )}
                        {newRowValues[f.name] && (
                          <button type="button" onClick={() => setNewRowValues((p) => ({ ...p, [f.name]: '' }))} className="p-0.5 text-muted-foreground/40 hover:text-destructive shrink-0">
                            <X className="h-3 w-3" />
                          </button>
                        )}
                      </div>
                    ) : f.field_type === 'relation' && f.related_table_id ? (
                      <div className="flex items-center gap-1 min-h-[28px]">
                        {newRowValues[f.name] && <RelationDisplay orgId={orgId} relatedTableId={f.related_table_id} recordId={newRowValues[f.name]} />}
                        {!newRowValues[f.name] && (
                          <RelationPickerCell
                            orgId={orgId}
                            relatedTableId={f.related_table_id}
                            value={newRowValues[f.name] ?? ''}
                            onCommit={(id) => setNewRowValues((p) => ({ ...p, [f.name]: id }))}
                          />
                        )}
                        {newRowValues[f.name] && (
                          <button type="button" onClick={() => setNewRowValues((p) => ({ ...p, [f.name]: '' }))} className="p-0.5 text-muted-foreground/40 hover:text-destructive shrink-0">
                            <X className="h-3 w-3" />
                          </button>
                        )}
                      </div>
                    ) : f.field_type === 'lookup' && f.formula ? (
                      <LookupPickerSelect
                        lookupId={f.formula}
                        value={newRowValues[f.name] ?? ''}
                        onChange={(v) => setNewRowValues((p) => ({ ...p, [f.name]: v }))}
                      />
                    ) : f.field_type === 'boolean' ? (
                      <input
                        type="checkbox"
                        checked={newRowValues[f.name] === 'true' || (newRowValues[f.name] as unknown as boolean) === true}
                        onChange={(e) => setNewRowValues((p) => ({ ...p, [f.name]: e.target.checked ? 'true' : 'false' }))}
                        className="h-3.5 w-3.5 rounded cursor-pointer"
                      />
                    ) : f.field_type === 'file' ? (
                      <FileCellDisplay
                        value={newRowValues[f.name]}
                        onChange={(v) => setNewRowValues((p) => ({ ...p, [f.name]: v }))}
                      />
                    ) : f.field_type === 'svg' ? (
                      <SvgCellDisplay
                        value={newRowValues[f.name]}
                        onChange={(v) => setNewRowValues((p) => ({ ...p, [f.name]: v }))}
                      />
                    ) : (
                      <input
                        type={
                          f.field_type === 'number' ? 'number' :
                          f.field_type === 'date' ? 'date' :
                          ['datetime', 'timestamp'].includes(f.field_type) ? 'datetime-local' :
                          'text'
                        }
                        value={newRowValues[f.name] ?? ''}
                        onChange={(e) => setNewRowValues((p) => ({ ...p, [f.name]: e.target.value }))}
                        placeholder={f.name}
                        className="h-6 w-full px-2 text-xs bg-background border border-input rounded text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                      />
                    )}
                  </td>
                ))}
                <td style={{ width: 40 }}>
                  <div className="flex items-center gap-0.5 px-1">
                    <button onClick={() => createRecordOffline(newRowValues as Record<string, unknown>)} className="p-0.5 text-success hover:text-success/80">
                      <Check className="h-3 w-3" />
                    </button>
                    <button onClick={() => setAddingRow(false)} className="p-0.5 text-muted-foreground hover:text-foreground">
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                </td>
              </tr>
            ) : (
              <tr className="border-b border-border/30">
                <td colSpan={fields.length + 1} className="px-3 py-1.5">
                  <button onClick={startAddRow} className="flex items-center gap-1.5 text-xs text-muted-foreground/50 hover:text-muted-foreground transition-colors">
                    <Plus className="h-3.5 w-3.5" />Add row
                  </button>
                </td>
              </tr>
            )}

            {displayRows.length === 0 && !addingRow && (
              <tr>
                <td colSpan={fields.length + 1} className="px-3 py-10 text-center text-sm text-muted-foreground">
                  {activeColFilters.length > 0 || search ? 'No records match your search — try clearing filters' : 'No records yet'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {/* Bulk action bar */}
      {selectedRows.size > 0 && (
        <div className="flex items-center gap-2 px-2 py-1.5 rounded-md bg-primary/10 border border-primary/20 text-xs text-foreground">
          <span className="text-primary font-medium">{selectedRows.size} selected</span>
          <button
            type="button"
            onClick={() => {
              if (window.confirm(`Delete ${selectedRows.size} record${selectedRows.size > 1 ? 's' : ''}? This cannot be undone.`)) {
                bulkDeleteMutation.mutate([...selectedRows])
              }
            }}
            disabled={bulkDeleteMutation.isPending}
            className="flex items-center gap-1 px-2 py-0.5 rounded bg-destructive/90 text-white hover:bg-destructive disabled:opacity-50 transition-colors"
          >
            <Trash2 className="h-3 w-3" />
            Delete {selectedRows.size}
          </button>
          <button
            type="button"
            onClick={() => setSelectedRows(new Set())}
            className="ml-auto text-muted-foreground hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Footer */}
      {total > 0 && (
        <div className="flex items-center justify-between px-1 py-1 text-sm text-muted-foreground">
          <span className="text-xs">
            {total} record{total !== 1 ? 's' : ''}
            {(activeColFilters.length > 0 || search) && ' (filtered)'}
            {' · '}showing {(page - 1) * pageSize + 1}–{Math.min(page * pageSize, total)}
          </span>
          {showPagination && (
            <div className="flex items-center gap-2">
              <div className="flex items-center gap-1.5">
                <span className="text-xs">Rows per page</span>
                <select
                  value={pageSize}
                  onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1) }}
                  className="text-xs bg-surface border border-border rounded px-1.5 py-0.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                >
                  {[10, 25, 50, 100].map((n) => <option key={n} value={n}>{n}</option>)}
                </select>
              </div>
              <div className="flex items-center gap-1">
                <button onClick={() => setPage(1)} disabled={page <= 1} className="p-1 rounded text-muted-foreground hover:text-foreground disabled:opacity-30">«</button>
                <button onClick={() => setPage((p) => p - 1)} disabled={page <= 1} className="p-1 rounded text-muted-foreground hover:text-foreground disabled:opacity-30">
                  <ChevronLeft className="h-3.5 w-3.5" />
                </button>
                <span className="text-xs px-1">{page} / {totalPages}</span>
                <button onClick={() => setPage((p) => p + 1)} disabled={page >= totalPages} className="p-1 rounded text-muted-foreground hover:text-foreground disabled:opacity-30">
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
                <button onClick={() => setPage(totalPages)} disabled={page >= totalPages} className="p-1 rounded text-muted-foreground hover:text-foreground disabled:opacity-30">»</button>
              </div>
            </div>
          )}
        </div>
      )}

      {formPopup && widget.source_id && (
        <FormPopupModal
          formId={formPopup.formId}
          tableId={widget.source_id}
          recordId={formPopup.recordId}
          orgId={orgId}
          appId={appId}
          onClose={() => setFormPopup(null)}
          onSuccess={() => {
            qc.invalidateQueries({ queryKey: ['table-records', widget.source_id] })
            setFormPopup(null)
          }}
        />
      )}

      <CellViewModal
        open={!!viewCell}
        title={viewCell?.title ?? ''}
        value={viewCell?.value}
        onSave={viewCell?.save}
        onClose={() => setViewCell(null)}
      />

      {showImport && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60" onClick={() => setShowImport(false)}>
          <div className="bg-surface rounded-xl border border-border shadow-xl w-full max-w-md mx-4 p-6 space-y-4" onClick={(e) => e.stopPropagation()}>
            <h2 className="text-base font-semibold text-foreground">Import Excel</h2>
            <p className="text-sm text-muted-foreground">Upload an .xlsx file. First row must be a header row with column names matching table fields.</p>

            {importResult ? (
              <div className="rounded-lg border border-border bg-card p-4 text-sm space-y-1">
                <p className="font-medium text-foreground">Import complete</p>
                <p className="text-muted-foreground"><span className="text-green-400 font-medium">{importResult.created}</span> records created</p>
                <p className="text-muted-foreground"><span className="text-blue-400 font-medium">{importResult.updated}</span> records updated</p>
              </div>
            ) : (
              <>
                <div
                  className="border-2 border-dashed border-border rounded-lg p-6 text-center cursor-pointer hover:border-primary/50 transition-colors"
                  onClick={() => importFileRef.current?.click()}
                >
                  <Upload className="h-8 w-8 mx-auto mb-2 text-muted-foreground/50" />
                  {importFile
                    ? <p className="text-sm font-medium text-foreground">{importFile.name}</p>
                    : <p className="text-sm text-muted-foreground">Click to choose an Excel file (.xlsx)</p>
                  }
                  <input ref={importFileRef} type="file" accept=".xlsx,.xls" className="sr-only" onChange={handleExcelFileChange} />
                </div>

                {importError && (
                  <div className="flex items-center gap-2 text-sm text-destructive bg-destructive/10 rounded-md px-3 py-2">
                    <AlertCircle className="h-4 w-4 shrink-0" />{importError}
                  </div>
                )}

                {importFile && tableInfo && (
                  <div className="space-y-2">
                    <p className="text-sm font-medium text-foreground">Match &amp; update existing records by</p>
                    <p className="text-xs text-muted-foreground -mt-1">Check the column to match on. Matching rows get <span className="text-blue-400">updated</span>; non-matching rows get <span className="text-green-400">inserted</span>. Leave all unchecked to always insert.</p>
                    <div className="rounded-md border border-border bg-card p-3 space-y-2 max-h-40 overflow-y-auto">
                      {tableInfo.fields.filter(f => !f.is_system && f.field_type !== 'formula').map(f => (
                        <label key={f.id} className="flex items-center gap-2.5 cursor-pointer">
                          <input type="checkbox" checked={importUniqueFields.has(f.name)} onChange={() => toggleUniqueField(f.name)} className="accent-primary h-3.5 w-3.5" />
                          <span className="text-sm text-foreground">{f.name}</span>
                          {f.is_unique && <span className="text-[10px] text-muted-foreground border border-border rounded px-1">unique</span>}
                        </label>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}

            <div className="flex justify-end gap-2 pt-1">
              <Button variant="outline" size="sm" onClick={() => setShowImport(false)}>{importResult ? 'Close' : 'Cancel'}</Button>
              {!importResult && (
                <Button size="sm" disabled={!importFile} isLoading={importMutation.isPending} onClick={() => importMutation.mutate()}>
                  Import
                </Button>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

// ── Kanban widget ─────────────────────────────────────────────────────────────

function KanbanWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const qc = useQueryClient()
  const publishedReports = useContext(PublishedReportsContext)
  const inPortal = publishedReports !== null

  const { data: liveKanban, isLoading: kanbanLoading } = useQuery({
    queryKey: ['report', widget.source_id],
    queryFn: () => reportsApi.get(orgId, appId, widget.source_id),
    staleTime: 30_000,
    enabled: !inPortal,
  })
  const kanban = inPortal ? (publishedReports?.[widget.source_id] ?? null) : liveKanban

  const cfg = (kanban?.config) as KanbanConfig | undefined

  const { data: tableInfo } = useQuery({
    queryKey: ['table', cfg?.table_id],
    queryFn: () => tablesApi.get(orgId, cfg!.table_id),
    enabled: !!cfg?.table_id,
    staleTime: 300_000,
  })

  const scopeChain = useScopeChain(tableInfo, orgId)

  const { records: unfilteredRecords, isLoading: recordsLoading } = useAllRecordsOfflineAware(orgId, cfg?.table_id, {
    pageSize: 500, scopeChain, enabled: !!cfg?.table_id,
  })
  // Cross-filter from elsewhere on the page, applied to the rows this widget
  // already holds.
  const crossFilters = useCrossFilterFor(cfg?.table_id, widget.id)
  const rawRecords = useMemo(
    () => applyColumnFilters(unfilteredRecords, crossFilters),
    [unfilteredRecords, crossFilters],
  )

  // ── Cross-filter: publish ─────────────────────────────────────────────────
  // A kanban column IS a slice — clicking its header filters the page by
  // `column_field = <column>`, exactly as clicking a bar does.
  const { toggle } = useCrossFilterControl()
  const own = useOwnCrossFilter(widget.id)
  const selectedColumns = useMemo(
    () => (own ? selectedSliceNames(own.filters, cfg?.column_field) : []),
    [own, cfg?.column_field],
  )
  const onColumnSelect = useCallback((col: string, e: React.MouseEvent) => {
    if (!cfg?.table_id || !cfg.column_field) return
    const picked = sliceToFilters({ x_field: cfg.column_field }, { name: col })
    if (!picked.length) return
    const additive = e.ctrlKey || e.metaKey || e.shiftKey
    toggle({
      sourceWidgetId: widget.id,
      tableId: cfg.table_id,
      filters: mergeSelectionFilters(own?.filters, picked, additive),
    })
  }, [cfg, own, toggle, widget.id])

  // ── Record drill ──────────────────────────────────────────────────────────
  // A card is one record, not a selection: clicking it opens that record's own
  // screen (the same ?record= convention the data grid uses), rather than
  // publishing a filter. Unset → cards keep opening their linked form popup.
  // Widget config, not the kanban's own config: the same kanban is reused on
  // several pages and the record page is page context, like the drill target.
  // `openDetail` is the floor under that: with no record page and no linked
  // form the card used to be inert, which is the "kanban isn't interactive"
  // complaint. Now every card opens something.
  const openRecord = useOpenRecord(orgId, appId, widget.config?.record_page_id)
  const { openDetail, panel: recordPanel } = useRecordDrill(orgId, appId, widget)

  // If column_field is a relation field, load related records to resolve UUIDs → labels
  const colFieldMeta = tableInfo?.fields.find((f) => f.name === cfg?.column_field)
  const colRelatedTableId = colFieldMeta?.field_type === 'relation' ? colFieldMeta.related_table_id : null
  const colLookupId = colFieldMeta?.field_type === 'lookup' ? (colFieldMeta.formula ?? null) : null

  const { data: colRelatedInfo } = useQuery({
    queryKey: ['table', colRelatedTableId],
    queryFn: () => tablesApi.get(orgId, colRelatedTableId!),
    enabled: !!colRelatedTableId,
    staleTime: 300_000,
  })

  const { data: colRelatedRecords } = useQuery({
    queryKey: ['all-records', colRelatedTableId],
    queryFn: () => tablesApi.listRecords(orgId, colRelatedTableId!, { page_size: 500 }),
    enabled: !!colRelatedTableId,
    staleTime: 60_000,
  })

  const { data: colLookupOptions = [] } = useQuery({
    queryKey: ['lookup-options', colLookupId],
    queryFn: () => lookupsApi.resolve(colLookupId!),
    enabled: !!colLookupId,
    staleTime: 300_000,
  })

  const columnLabels = useMemo(() => {
    if (colLookupOptions.length > 0) {
      return Object.fromEntries(colLookupOptions.map((o: { value: string; label: string }) => [o.value, o.label]))
    }
    if (!colRelatedTableId || !colRelatedRecords || !colRelatedInfo) return undefined
    const lf = colRelatedInfo.fields.find((f) => !f.is_system && !f.is_primary_key && f.field_type !== 'formula')?.name
    const map: Record<string, string> = {}
    for (const r of colRelatedRecords.items) {
      const id = String(r['id'])
      map[id] = lf && r[lf] != null && r[lf] !== '' ? String(r[lf]) : id.slice(0, 8)
    }
    return map
  }, [colLookupOptions, colRelatedTableId, colRelatedRecords, colRelatedInfo])

  const fieldMeta = useMemo(() =>
    Object.fromEntries((tableInfo?.fields ?? []).map((f) => [f.name, { field_type: f.field_type, related_table_id: f.related_table_id, linked_form_id: f.linked_form_id }])),
    [tableInfo],
  )

  const [kanbanSearch, setKanbanSearch] = useState('')
  const [kanbanFieldFilters, setKanbanFieldFilters] = useState<Record<string, string>>({})

  const filterableFields = useMemo(
    () => (tableInfo?.fields ?? []).filter((f) => !f.is_primary_key && !SYSTEM_FIELDS.has(f.name) && f.name !== cfg?.column_field),
    [tableInfo, cfg?.column_field],
  )

  const filteredRecords = useMemo(() => {
    const base = rawRecords as Record<string, unknown>[]
    if (!kanbanSearch && Object.keys(kanbanFieldFilters).length === 0) return base
    const lower = kanbanSearch.toLowerCase()
    return base.filter((record) => {
      if (kanbanSearch) {
        const hay = [cfg?.title_field ?? '', ...(cfg?.secondary_fields ?? [])]
          .map((f) => String(record[f] ?? '')).join(' ').toLowerCase()
        if (!hay.includes(lower)) return false
      }
      for (const [f, v] of Object.entries(kanbanFieldFilters)) {
        if (!String(record[f] ?? '').toLowerCase().includes(v.toLowerCase())) return false
      }
      return true
    })
  }, [rawRecords, kanbanSearch, kanbanFieldFilters, cfg?.title_field, cfg?.secondary_fields])

  // All three writes are offline-aware: network-first, queued to the outbox +
  // optimistic corpus patch when offline (a card moved offline syncs on
  // reconnect). invalidateQueries refreshes from corpus/server as appropriate.
  const moveMutation = useMutation({
    mutationFn: ({ recordId, newValue }: { recordId: string; newValue: string }) =>
      offlineUpdateRecord(qc, orgId, cfg!.table_id, recordId, { [cfg!.column_field]: newValue }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['all-records', cfg?.table_id] }),
  })

  const addMutation = useMutation({
    mutationFn: (columnValue: string) =>
      offlineCreateRecord(qc, orgId, cfg!.table_id, { [cfg!.column_field]: columnValue }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['all-records', cfg?.table_id] }),
  })

  const reorderMutation = useMutation({
    mutationFn: (card_order: Record<string, string[]>) =>
      reportsApi.update(orgId, appId, widget.source_id, { config: { ...cfg!, card_order } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['report', widget.source_id] }),
  })

  if (kanbanLoading || recordsLoading) {
    return <p className="text-xs text-muted-foreground text-center py-6">Loading…</p>
  }

  if (!cfg?.column_field || !cfg?.title_field) {
    return (
      <WidgetEmpty
        icon={AlertCircle}
        message="Board not fully configured"
        hint="Open the Kanban builder and set the Column field and Title field."
      />
    )
  }

  // A widget set to Short / Tall / Full has a definite height, and the board
  // should take it rather than sitting at its own `column_height` cap and
  // leaving the rest of the card empty. On 'auto' the board sizes itself, as
  // before — see `KanbanBoard`'s `fillHeight`.
  const boardFills = isFixedHeight(widget) || isStretchHeight(widget)

  return (
    <div className={boardFills ? 'flex flex-col h-full min-h-0' : undefined}>
      <div className={boardFills ? 'shrink-0' : undefined}>
        <KanbanSearchBar
          fields={filterableFields}
          totalCount={rawRecords.length}
          filteredCount={filteredRecords.length}
          onSearchChange={setKanbanSearch}
          onFilterChange={setKanbanFieldFilters}
        />
      </div>
      <KanbanBoard
        config={colLookupOptions.length > 0 && (cfg!.column_order ?? []).length === 0
          ? { ...cfg!, column_order: colLookupOptions.map((o: { value: string }) => o.value) }
          : cfg!}
        records={filteredRecords}
        onMoveCard={(recordId, newValue) => moveMutation.mutate({ recordId, newValue })}
        onAddCard={(columnValue) => addMutation.mutate(columnValue)}
        onReorderCards={(col, orderedIds) =>
          reorderMutation.mutate({ ...(cfg!.card_order ?? {}), [col]: orderedIds })
        }
        columnLabels={columnLabels}
        fieldMeta={fieldMeta}
        orgId={orgId}
        appId={appId}
        onColumnSelect={cfg.table_id ? onColumnSelect : undefined}
        selectedColumns={selectedColumns}
        onOpenRecord={openRecord}
        onOpenDetail={cfg.table_id ? (recordId) => openDetail(cfg.table_id, recordId) : undefined}
        fillHeight={boardFills}
      />
      {recordPanel}
    </div>
  )
}

// ── Schedule widget ───────────────────────────────────────────────────────────

function ScheduleWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const [schedSearch, setSchedSearch] = useState('')
  const [schedFieldFilters, setSchedFieldFilters] = useState<Record<string, string>>({})
  const publishedReports = useContext(PublishedReportsContext)
  const inPortal = publishedReports !== null

  const { data: liveSchedule, isLoading: scheduleLoading } = useQuery({
    queryKey: ['report', widget.source_id],
    queryFn: () => reportsApi.get(orgId, appId, widget.source_id),
    staleTime: 30_000,
    enabled: !inPortal,
  })
  const schedule = inPortal ? (publishedReports?.[widget.source_id] ?? null) : liveSchedule

  const cfg = (schedule?.published_config ?? schedule?.config) as ScheduleConfig | undefined

  const { data: schedTableInfo } = useQuery({
    queryKey: ['table', cfg?.table_id],
    queryFn: () => tablesApi.get(orgId, cfg!.table_id),
    enabled: !!cfg?.table_id,
    staleTime: 300_000,
  })

  const schedScopeChain = useScopeChain(schedTableInfo, orgId)

  // Clicking a chip or a Gantt bar opens the record — the configured record page
  // if there is one, otherwise the detail panel in place.
  const { openRecord, panel: recordPanel } = useRecordDrill(orgId, appId, widget)

  const { records: schedRecords, isLoading: recordsLoading } = useAllRecordsOfflineAware(orgId, cfg?.table_id, {
    pageSize: 500, scopeChain: schedScopeChain, enabled: !!cfg?.table_id,
  })
  const crossFilters = useCrossFilterFor(cfg?.table_id, widget.id)

  const rawRecords = useMemo(
    () => applyColumnFilters(schedRecords, crossFilters),
    [schedRecords, crossFilters],
  )

  const filterableFields = useMemo(
    () => (schedTableInfo?.fields ?? []).filter((f) => !f.is_primary_key && !SYSTEM_FIELDS.has(f.name) && !DATE_TYPES.has(f.field_type)),
    [schedTableInfo],
  )

  const filteredRecords = useMemo(() => {
    const base = rawRecords as Record<string, unknown>[]
    if (!schedSearch && Object.keys(schedFieldFilters).length === 0) return base
    const lower = schedSearch.toLowerCase()
    return base.filter((r) => {
      if (schedSearch) {
        const hay = Object.values(r).map((v) => String(v ?? '')).join(' ').toLowerCase()
        if (!hay.includes(lower)) return false
      }
      for (const [f, v] of Object.entries(schedFieldFilters)) {
        if (!String(r[f] ?? '').toLowerCase().includes(v.toLowerCase())) return false
      }
      return true
    })
  }, [rawRecords, schedSearch, schedFieldFilters])

  if (scheduleLoading || recordsLoading) {
    return <p className="text-xs text-muted-foreground text-center py-6">Loading…</p>
  }

  if (!cfg?.date_field || !cfg?.title_field) {
    return (
      <WidgetEmpty
        icon={AlertCircle}
        message="Schedule not fully configured"
        hint="Open the Schedule builder and set the Date field and Title field."
      />
    )
  }

  return (
    <div>
      <ScheduleSearchBar
        fields={filterableFields}
        totalCount={rawRecords.length}
        filteredCount={filteredRecords.length}
        onSearchChange={setSchedSearch}
        onFilterChange={setSchedFieldFilters}
      />
      <ScheduleViewPanel
        config={cfg}
        records={filteredRecords}
        orgId={orgId}
        onOpenRecord={(recordId) => openRecord(cfg.table_id, recordId)}
      />
      {recordPanel}
    </div>
  )
}

// ── Chart widget ─────────────────────────────────────────────────────────────

function ChartWidget({ orgId, appId, widget, fill }: { orgId: string; appId: string; widget: WidgetDef; fill?: boolean }) {
  const publishedReports = useContext(PublishedReportsContext)
  const inPortal = publishedReports !== null
  const { toggle } = useCrossFilterControl()

  // An inline spec is the whole chart: same shape as a Report's config, saved
  // in the layout, so there is no report row to fetch and none to be missing.
  // A widget with one never looks at `source_id`.
  const inlineSpec = widget.config?.chart_spec as ChartConfig | undefined

  const { data: liveChart, isLoading: chartLoading } = useQuery({
    queryKey: ['report', widget.source_id],
    queryFn: () => reportsApi.get(orgId, appId, widget.source_id),
    staleTime: 30_000,
    enabled: !inPortal && !inlineSpec,
  })
  const chart = inPortal ? (publishedReports?.[widget.source_id] ?? null) : liveChart

  const cfg = inlineSpec ?? ((chart?.config) as ChartConfig | undefined)
  const isViewMode = !inlineSpec && !!chart?.view_id

  const { data: tableInfo } = useQuery({
    queryKey: ['table', cfg?.table_id],
    queryFn: () => tablesApi.get(orgId, cfg!.table_id),
    enabled: !isViewMode && !!cfg?.table_id,
    staleTime: 300_000,
  })

  const scopeChain = useScopeChain(tableInfo, orgId)

  const { records: tableRecords, isLoading: tableLoading } = useAllRecordsOfflineAware(orgId, cfg?.table_id, {
    pageSize: 500, scopeChain, enabled: !isViewMode && !!cfg?.table_id,
  })

  const { data: viewResult, isLoading: viewLoading } = useQuery({
    queryKey: ['view-run', chart?.view_id],
    queryFn: () => viewsApi.runSaved(chart!.view_id!),
    enabled: isViewMode && !!chart?.view_id,
    staleTime: 15_000,
    ...useAutoRefresh(),
  })

  const viewRows = viewResult?.rows ?? []
  const viewColumns = viewResult?.columns ?? []
  const filteredViewRows = useGlobalFilteredRows(viewRows, viewColumns)

  const rawRecords: Record<string, unknown>[] = isViewMode
    ? filteredViewRows
    : tableRecords
  const recordsLoading = isViewMode ? viewLoading : tableLoading

  // ── Cross-filter: consume ─────────────────────────────────────────────────
  // A chart never applies its own selection (it would collapse to the one slice
  // you just clicked), which `useCrossFilterFor` enforces via the widget id.
  const incoming = useCrossFilterFor(cfg?.table_id, widget.id)
  const records = useMemo(() => applyColumnFilters(rawRecords, incoming), [rawRecords, incoming])

  // ── Cross-filter: publish ─────────────────────────────────────────────────
  // This chart's own selection: what it highlights, and what its drill-down
  // button carries. Other charts' selections narrow its data instead (above).
  const own = useOwnCrossFilter(widget.id)
  const activeSlices = useMemo(
    () => (own ? selectedSliceNames(own.filters, cfg?.x_field) : []),
    [own, cfg?.x_field],
  )

  const onSliceClick = useCallback(
    (slice: { name?: string | null; series?: string | null; additive?: boolean }) => {
      if (!cfg?.table_id) return
      const picked = sliceToFilters(cfg, slice)
      if (!picked.length) return
      // Ctrl/cmd/shift-click adds the slice to this chart's selection (several
      // slices read as `Status in (…)`); a plain click replaces it. Either way
      // the other charts' selections are untouched and still AND in.
      const filters = mergeSelectionFilters(own?.filters, picked, !!slice.additive)
      toggle({ sourceWidgetId: widget.id, tableId: cfg.table_id, filters })
    },
    [cfg, own, toggle, widget.id],
  )

  if (chartLoading || recordsLoading) {
    return <p className="text-xs text-muted-foreground text-center py-6">Loading…</p>
  }

  if (!cfg?.x_field) {
    return (
      <WidgetEmpty
        icon={AlertCircle}
        message="Chart not configured"
        hint="Open the Chart builder and set the X-axis field."
      />
    )
  }

  return (
    <ChartRenderer
      config={cfg}
      records={records}
      fill={fill}
      onSliceClick={cfg.table_id ? onSliceClick : undefined}
      activeSlices={activeSlices}
    />
  )
}

function MapDashboardWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const publishedReports = useContext(PublishedReportsContext)
  const inPortal = publishedReports !== null

  const { data: liveMap, isLoading } = useQuery({
    queryKey: ['report', widget.source_id],
    queryFn: () => reportsApi.get(orgId, appId, widget.source_id),
    staleTime: 30_000,
    enabled: !inPortal,
  })
  const map = inPortal ? (publishedReports?.[widget.source_id] ?? null) : liveMap

  const cfg = (map?.config) as MapConfig | undefined

  const { data: tableInfo } = useQuery({
    queryKey: ['table', cfg?.table_id],
    queryFn: () => tablesApi.get(orgId, cfg!.table_id),
    enabled: !!cfg?.table_id,
    staleTime: 300_000,
  })

  const scopeChain = useScopeChain(tableInfo, orgId)
  const crossFilters = useCrossFilterFor(cfg?.table_id, widget.id)

  if (isLoading) {
    return <p className="text-xs text-muted-foreground text-center py-6">Loading…</p>
  }
  if (!cfg?.lat_field || !cfg?.lng_field) {
    return (
      <WidgetEmpty
        icon={AlertCircle}
        message="Map not configured"
        hint="Open the Map builder and set the Latitude and Longitude fields."
      />
    )
  }
  return <MapWidget config={cfg} orgId={orgId} appId={appId} scopeChain={scopeChain} filters={crossFilters} />
}

// ── Timesheet widget ──────────────────────────────────────────────────────────

function TimesheetDashboardWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const qc = useQueryClient()
  const currentUser = useAuthStore((s) => s.user)
  const [weekStart, setWeekStart] = useState<Date>(() => {
    const d = new Date()
    const day = d.getDay()
    const diff = (day === 0 ? -6 : 1 - day)
    d.setDate(d.getDate() + diff)
    d.setHours(0, 0, 0, 0)
    return d
  })
  const [searchText, setSearchText] = useState('')
  const [showEntriesOnly, setShowEntriesOnly] = useState(false)
  const [myEntriesOnly, setMyEntriesOnly] = useState(false)

  const publishedReports = useContext(PublishedReportsContext)
  const inPortal = publishedReports !== null

  const { data: liveTs, isLoading: tsLoading } = useQuery({
    queryKey: ['report', widget.source_id],
    queryFn: () => reportsApi.get(orgId, appId, widget.source_id),
    staleTime: 30_000,
    enabled: !inPortal,
  })
  const ts = inPortal ? (publishedReports?.[widget.source_id] ?? null) : liveTs

  const rawCfg = (ts?.published_config ?? ts?.config) as TimesheetConfig | undefined
  // Reports created by the App Builder before it set config.table_id carry
  // the table only on the report itself.
  const cfg = rawCfg && !rawCfg.table_id && ts?.table_id ? { ...rawCfg, table_id: ts.table_id } : rawCfg

  const { data: tableInfo } = useQuery({
    queryKey: ['table', cfg?.table_id],
    queryFn: () => tablesApi.get(orgId, cfg!.table_id),
    enabled: !!cfg?.table_id,
    staleTime: 300_000,
  })

  const scopeChain = useScopeChain(tableInfo, orgId)

  const { records: unfilteredTimesheetRecords } = useAllRecordsOfflineAware(orgId, cfg?.table_id, {
    pageSize: 2000, scopeChain, enabled: !!cfg?.table_id,
  })
  const crossFilters = useCrossFilterFor(cfg?.table_id, widget.id)
  const timesheetRecords = useMemo(
    () => applyColumnFilters(unfilteredTimesheetRecords, crossFilters),
    [unfilteredTimesheetRecords, crossFilters],
  )

  // Reads only `cfg.row_field`, so hoist it to a scalar the memo can depend on
  // directly (rather than the whole `cfg` object).
  const rowField = cfg?.row_field
  const autoRowTableId = useMemo(() => {
    if (!rowField || !tableInfo) return null
    return tableInfo.fields?.find((f: { name: string; related_table_id?: string | null }) => f.name === rowField)?.related_table_id ?? null
  }, [rowField, tableInfo])
  const effectiveRowTableId = autoRowTableId ?? cfg?.row_table_id ?? null

  const { data: rowTableInfo } = useQuery({
    queryKey: ['table', effectiveRowTableId],
    queryFn: () => tablesApi.get(orgId, effectiveRowTableId!),
    enabled: !!effectiveRowTableId,
    staleTime: 300_000,
  })

  const { records: rowItems } = useAllRecordsOfflineAware(orgId, effectiveRowTableId ?? undefined, {
    pageSize: 500, enabled: !!effectiveRowTableId,
  })

  const upsertMutation = useMutation({
    mutationFn: async ({ dateStr, rowId, hours, existingId }: { dateStr: string; rowId: string; hours: number; existingId?: string }) => {
      if (!cfg) return
      // Offline-aware: queues to the outbox + patches the corpus when offline.
      if (existingId) {
        return offlineUpdateRecord(qc, orgId, cfg.table_id, existingId, { [cfg.hours_field]: hours })
      }
      return offlineCreateRecord(qc, orgId, cfg.table_id, {
        [cfg.date_field]: dateStr,
        [cfg.row_field]: rowId,
        [cfg.hours_field]: hours,
        ...(cfg.owner_field && currentUser ? { [cfg.owner_field]: currentUser.id } : {}),
      })
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['all-records', cfg?.table_id] }),
  })

  if (tsLoading) return <p className="text-xs text-muted-foreground text-center py-6">Loading…</p>

  if (!cfg?.date_field || !cfg?.hours_field || !cfg?.row_field) {
    return (
      <WidgetEmpty
        icon={AlertCircle}
        message="Timesheet not fully configured"
        hint="Open the Timesheet builder and set the required fields."
      />
    )
  }

  const prevWeek = () => setWeekStart((d) => { const n = new Date(d); n.setDate(n.getDate() - 7); return n })
  const nextWeek = () => setWeekStart((d) => { const n = new Date(d); n.setDate(n.getDate() + 7); return n })
  const today = () => {
    const d = new Date(); const day = d.getDay(); const diff = day === 0 ? -6 : 1 - day
    d.setDate(d.getDate() + diff); d.setHours(0, 0, 0, 0); setWeekStart(d)
  }

  return (
    <div className="space-y-2 p-3">
      <div className="flex items-center gap-1.5 flex-wrap">
        <button onClick={prevWeek} className="p-1 rounded hover:bg-muted/50 text-muted-foreground hover:text-foreground transition-colors">
          <ChevronLeft className="h-3.5 w-3.5" />
        </button>
        <button onClick={today} className="text-[11px] px-2 py-0.5 rounded border border-border hover:bg-muted/50 text-muted-foreground hover:text-foreground transition-colors">
          Today
        </button>
        <WeekJumpPicker
          weekStart={weekStart}
          onJump={setWeekStart}
          label={(() => {
            const end = new Date(weekStart)
            end.setDate(end.getDate() + 6)
            const s = weekStart.toLocaleDateString('en-US', { month: 'short', day: 'numeric' })
            const e = end.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' })
            return `${s} – ${e}`
          })()}
        />
        <button onClick={nextWeek} className="p-1 rounded hover:bg-muted/50 text-muted-foreground hover:text-foreground transition-colors">
          <ChevronRight className="h-3.5 w-3.5" />
        </button>

        <div className="w-px h-4 bg-border mx-0.5" />

        {/* Search input */}
        <div className="relative">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground pointer-events-none" />
          <input
            value={searchText}
            onChange={(e) => setSearchText(e.target.value)}
            placeholder="Search rows…"
            className="h-6 pl-6 pr-6 text-[11px] rounded border border-input bg-background text-foreground placeholder:text-muted-foreground/60 outline-none focus:ring-1 focus:ring-ring w-28"
          />
          {searchText && (
            <button onClick={() => setSearchText('')} className="absolute right-1.5 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
              <X className="h-2.5 w-2.5" />
            </button>
          )}
        </div>

        <button
          onClick={() => setShowEntriesOnly((v) => !v)}
          className={cn(
            'h-6 px-2 text-[11px] rounded border transition-colors',
            showEntriesOnly
              ? 'bg-primary/10 border-primary/40 text-primary'
              : 'border-input text-muted-foreground hover:text-foreground hover:border-border',
          )}
        >
          This week only
        </button>

        {cfg.owner_field && (
          <button
            onClick={() => setMyEntriesOnly((v) => !v)}
            className={cn(
              'h-6 px-2 text-[11px] rounded border transition-colors',
              myEntriesOnly
                ? 'bg-primary/10 border-primary/40 text-primary'
                : 'border-input text-muted-foreground hover:text-foreground hover:border-border',
            )}
          >
            My entries
          </button>
        )}
      </div>
      <TimesheetGrid
        config={cfg}
        records={timesheetRecords}
        rowItems={rowItems}
        rowTableFields={rowTableInfo?.fields}
        weekStart={weekStart}
        orgId={orgId}
        appId={appId}
        rowTableId={effectiveRowTableId ?? undefined}
        onUpsert={(dateStr, rowId, hours, existingId) => upsertMutation.mutate({ dateStr, rowId, hours, existingId })}
        searchText={searchText}
        showEntriesOnly={showEntriesOnly}
        myEntriesOnly={myEntriesOnly}
        currentUserId={currentUser?.id}
      />
    </div>
  )
}

// ── Link widget ───────────────────────────────────────────────────────────────

/**
 * A navigation button: another page of this app, one step back, or a URL.
 *
 * In the published portal a page link goes through the portal's own handler
 * (`PortalNavContext`). Routing at the builder's `/orgs/...` URL, as this did,
 * threw the viewer out of /published/ and into an authenticated screen.
 *
 * Back walks the viewer's own history. With nothing behind them — a shared
 * deep link, a fresh tab — it goes to the configured fallback page, else the
 * portal's home page, so on a hidden page it is never a dead button.
 */
function LinkWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const navigate = useNavigate()
  const location = useLocation()
  const portalNav = useContext(PortalNavContext)
  const cfg = widget.config ?? {}
  const linkType = cfg.link_type ?? 'page'
  const inPortalPath = location.pathname.startsWith('/published/')
  const label = cfg.button_label || (linkType === 'back' ? 'Back' : 'Go')
  const variant = (cfg.button_variant ?? 'default') as 'default' | 'outline' | 'secondary'
  const Icon = (cfg.icon ? PAGE_ICON_MAP[cfg.icon] : null) ?? (linkType === 'back' ? ArrowLeft : Link2)
  const align = cfg.align ?? (linkType === 'back' ? 'left' : 'center')

  const openPage = (pageId: string) => {
    if (portalNav) {
      try {
        portalNav.onNavigatePage(pageId)
      } catch {
        // The target exists in the draft but not in the published snapshot.
        toast({ title: 'Page not available', description: 'This page has not been published yet.', variant: 'destructive' })
      }
      return
    }
    navigate(inPortalPath
      ? `/published/${orgId}/${appId}/${pageId}`
      : `/orgs/${orgId}/apps/${appId}/pages/${pageId}/view`)
  }

  const goBack = () => {
    if (portalNav ? portalNav.canGoBack : ((window.history.state as { idx?: number } | null)?.idx ?? 0) > 0) {
      if (portalNav) portalNav.onBack()
      else navigate(-1)
    } else if (cfg.target_dashboard_id) {
      openPage(cfg.target_dashboard_id)
    } else if (inPortalPath) {
      // The portal root redirects to the app's home page.
      navigate(`/published/${orgId}/${appId}`)
    }
  }

  const handleClick = () => {
    if (linkType === 'back') goBack()
    else if (linkType === 'url') { if (cfg.target_url) window.open(cfg.target_url, '_blank', 'noopener') }
    else if (cfg.target_dashboard_id) openPage(cfg.target_dashboard_id)
  }

  const disabledReason = linkType === 'url'
    ? (cfg.target_url ? undefined : 'This button has no URL behind it yet.')
    : linkType === 'page' && !cfg.target_dashboard_id
      ? 'This button has no page behind it yet.'
      : undefined

  return (
    <div className={cn('flex items-center', linkType === 'back' ? 'py-1' : 'p-6', justifyClass(align))}>
      <Button
        variant={variant}
        onClick={handleClick}
        disabled={!!disabledReason}
        title={disabledReason}
        style={accentStyle(variant === 'default' ? undefined : cfg.accent)}
      >
        <Icon className="h-3.5 w-3.5" />
        {label}
      </Button>
    </div>
  )
}

// ── ActionWidget ─────────────────────────────────────────────────────────────

/**
 * A button that runs a workflow. The only widget on a page that WRITES —
 * everything else is a view of something, this is the page doing something.
 *
 * Three things it deliberately gets right, because each one is the difference
 * between a usable button and a support ticket:
 *
 *  • **It knows the record it sits on.** On a record page (`?record=<id>`) the
 *    run is handed `{ id }`, so "Generate Quote" on Account 360 generates the
 *    quote for that account and not for nothing. Off a record page it sends an
 *    empty record, which is the right payload for "Run Nightly Sync".
 *  • **It reports what happened.** A workflow that fails returns
 *    `status: 'failed'` with a 200, so treating a resolved promise as success
 *    would show a green toast over a failed run.
 *  • **It refuses in advance, not after.** A user whose role lacks
 *    `workflow:run` sees the button disabled with the reason, instead of a
 *    403 they can do nothing with. The endpoint still enforces it per-workflow;
 *    this is courtesy, not security.
 */
function ActionWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const location = useLocation()
  const queryClient = useQueryClient()
  const workflowId = cfg.workflow_id ?? ''
  const label = cfg.button_label || widget.title || 'Run'
  const variant = (cfg.button_variant ?? 'default') as 'default' | 'outline' | 'secondary'
  const Icon = cfg.icon ? PAGE_ICON_MAP[cfg.icon] : null

  const recordId = new URLSearchParams(location.search).get(RECORD_PARAM)

  // App-level `workflow:run`. The endpoint additionally checks the permission
  // against THIS workflow id, so a role granted run on one workflow only still
  // sees an enabled button here and is allowed through there — the reverse
  // (enabled here, 403 there) is the case worth avoiding, and this covers it.
  const { data: perms } = useQuery({
    queryKey: ['my-permissions', appId],
    queryFn: () => membersApi.myPermissions(appId),
    staleTime: 5 * 60 * 1000,
    retry: false,
  })
  const canRun = !perms || perms.is_admin || perms.can?.workflow?.run !== false

  const run = useMutation({
    mutationFn: () =>
      workflowsApi.run(orgId, appId, workflowId, recordId ? { id: recordId } : {}),
    onSuccess: (result) => {
      if (result.status === 'failed') {
        toast({
          title: 'Workflow failed',
          description: result.error ?? 'The run stopped before it finished.',
          variant: 'destructive',
        })
        return
      }
      toast({
        title: cfg.success_message || `${label} finished`,
        description: `${result.steps_succeeded} of ${result.steps_total} steps ran.`,
        variant: 'success',
      })
      // A workflow that wrote rows should be visible without a reload. Broad on
      // purpose: the button has no idea which tables the workflow touched.
      void queryClient.invalidateQueries()
    },
    onError: (err: Error) => {
      toast({ title: 'Could not run', description: err.message, variant: 'destructive' })
    },
  })

  const handleClick = () => {
    if (!workflowId || run.isPending) return
    if (cfg.confirm_text && !window.confirm(cfg.confirm_text)) return
    run.mutate()
  }

  const disabledReason = !workflowId
    ? 'This button has no workflow behind it yet.'
    : !canRun
      ? 'Your role cannot run workflows in this app.'
      : undefined

  return (
    <div className={cn('flex items-center p-6', justifyClass(cfg.align ?? 'center'))}>
      <Button
        variant={variant}
        onClick={handleClick}
        disabled={!!disabledReason || run.isPending}
        title={disabledReason}
        style={accentStyle(variant === 'default' ? undefined : cfg.accent)}
      >
        {run.isPending
          ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
          : Icon
            ? <Icon className="h-3.5 w-3.5" />
            : <Play className="h-3.5 w-3.5" />}
        {run.isPending ? 'Running…' : label}
      </Button>
    </div>
  )
}

// ── CountWidget ──────────────────────────────────────────────────────────────

/** Reduce a loaded corpus to one number. `count` never reaches here — it has a
 *  far cheaper server-side path — so this only covers the value aggregates. */
function reduceStat(rows: TableRecord[], aggregate: StatAggregate, measure: string): number | null {
  const nums = rows
    .map((r) => {
      const v = r[measure]
      return typeof v === 'number' ? v : Number(v)
    })
    .filter((n) => Number.isFinite(n))
  if (!nums.length) return aggregate === 'sum' ? 0 : null
  switch (aggregate) {
    case 'sum': return nums.reduce((a, b) => a + b, 0)
    case 'avg': return nums.reduce((a, b) => a + b, 0) / nums.length
    case 'min': return Math.min(...nums)
    case 'max': return Math.max(...nums)
    default: return nums.length
  }
}

/** The number a KPI shows.
 *
 *  Four sources, in order of cost: a saved view's server-computed count, a
 *  table's row total (a `page_size: 1` request that reads `total` and no rows),
 *  an aggregate over the table's rows (`sum` of an amount column — the loaded
 *  corpus, reduced client-side, exactly how the charts aggregate), and the
 *  cached corpus standing in for any of them while offline.
 *
 *  `spec.filters` are the author's own conditions ("stage != Won"), ANDed with
 *  whatever cross-filter the page has published, so a KPI can name a slice of a
 *  table without a saved view existing for it and still responds to a chart
 *  selection beside it.
 *
 *  Shared by the standalone `count` tile, every entry of a `stat_group` and
 *  every `progress` bar, so two widgets pointed at the same source can't
 *  disagree about the number. */
function useStatValue(
  orgId: string,
  spec: {
    sourceType?: 'table' | 'view'
    tableId?: string
    viewId?: string
    filters?: ColumnFilter[]
    aggregate?: StatAggregate
    measure?: string
  },
  widgetId: string,
): { count: number | null; isLoading: boolean; isUnconfigured: boolean } {
  const isView = spec.sourceType === 'view'
  const tableId = spec.tableId ?? ''
  const viewId = spec.viewId ?? ''
  // An aggregate needs the rows themselves; a plain count only needs `total`.
  // A missing `measure` falls back to counting rather than rendering nothing.
  const aggregate = spec.aggregate && spec.aggregate !== 'count' && spec.measure
    ? spec.aggregate
    : null

  const { data: tableInfo } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId, tableId),
    staleTime: 300_000,
    enabled: !isView && !!tableId,
  })
  const scopeChain = useScopeChain(tableInfo, orgId)
  const isOnline = useOnlineStatus()
  // A chart selection on this page narrows the count server-side, so the number
  // agrees with the client-filtered widgets beside it.
  const crossFilters = useCrossFilterFor(tableId || null, widgetId)
  const staticFilters = spec.filters
  const filters = useMemo(
    () => (staticFilters?.length ? [...staticFilters, ...crossFilters] : crossFilters),
    [staticFilters, crossFilters],
  )

  const { data: tableResult, isLoading: tableLoading } = useQuery({
    queryKey: ['count-table', tableId, scopeChain, filtersKey(filters)],
    queryFn: () => tablesApi.listRecords(orgId, tableId, {
      page_size: 1,
      scope_chain: scopeChain ?? undefined,
      filters: filters.length ? filters : undefined,
    }),
    enabled: isOnline && !isView && !!tableId && !aggregate,
    staleTime: 30_000,
    ...useAutoRefresh(),
  })

  const { data: viewCountResult, isLoading: viewLoading } = useQuery({
    queryKey: ['count-view', viewId],
    queryFn: () => viewsApi.countSaved(viewId),
    enabled: isOnline && isView && !!viewId,
    staleTime: 30_000,
    ...useAutoRefresh(),
  })

  // The corpus: an aggregate's only source, and the offline fallback for a
  // count. (A view count is server-computed SQL and can't be derived offline.)
  const needsCorpus = (!!aggregate || !isOnline) && !isView && !!tableId
  const { records: corpus, isLoading: corpusLoading } = useAllRecordsOfflineAware(
    orgId, tableId || undefined, { pageSize: 2000, scopeChain, enabled: needsCorpus },
  )
  const fromCorpus = useMemo(() => {
    if (!needsCorpus) return null
    const rows = applyColumnFilters(corpus, filters)
    return aggregate ? reduceStat(rows, aggregate, spec.measure!) : rows.length
  }, [needsCorpus, corpus, filters, aggregate, spec.measure])

  if (isView) {
    return {
      count: viewCountResult?.count ?? null,
      isLoading: viewLoading,
      isUnconfigured: !viewId,
    }
  }
  return {
    count: (aggregate || !isOnline) ? fromCorpus : (tableResult?.total ?? null),
    isLoading: (aggregate || !isOnline) ? corpusLoading : (isOnline && tableLoading),
    isUnconfigured: !tableId,
  }
}

function CountWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const { count, isLoading, isUnconfigured } = useStatValue(
    orgId,
    {
      sourceType: cfg.count_source_type,
      tableId: cfg.count_table_id,
      viewId: cfg.count_view_id,
      // `filters` is where the App Builder used to put them (it now writes
      // count_filters); read it so those tiles stop showing unfiltered counts.
      filters: cfg.count_filters ?? (cfg as { filters?: ColumnFilter[] }).filters,
      aggregate: cfg.aggregate,
      measure: cfg.measure,
    },
    widget.id,
  )

  // Inline lookup, not a helper call: React's static-components rule wants a
  // plain component reference here. Unknown names render nothing.
  const Icon = cfg.icon ? PAGE_ICON_MAP[cfg.icon] : null
  const align = cfg.align ?? 'center'
  const openTarget = useStaticDrillTarget(orgId, appId, widget)

  const body = (
    <>
      {Icon && (
        // Tint the chip with the accent at low alpha. Tailwind 3 can't apply an
        // opacity modifier to `currentColor`, so the wash is an inline style.
        <span
          className="mb-3 flex h-9 w-9 items-center justify-center rounded-lg bg-muted/40"
          style={cfg.accent ? { color: cfg.accent, backgroundColor: `${cfg.accent}1f` } : undefined}
        >
          <Icon className="h-4 w-4" />
        </span>
      )}
      {isUnconfigured ? (
        <span className="text-sm text-muted-foreground">Not configured</span>
      ) : isLoading ? (
        <Skeleton className="h-14 w-28 rounded-lg" />
      ) : (
        <span
          className={cn('font-bold tabular-nums leading-none', STAT_SIZE_CLASS[cfg.stat_size ?? 'lg'])}
          style={accentStyle(cfg.accent)}
        >
          {count == null ? '—' : formatStat(count, cfg.stat_format)}
        </span>
      )}
      <span className="mt-3 text-sm text-muted-foreground">{widget.title}</span>
      <DeltaBadge
        orgId={orgId}
        tableId={cfg.count_table_id}
        dateField={cfg.delta_date_field}
        period={cfg.delta_period}
        className="mt-1"
      />
      {cfg.stat_caption && (
        <span className="mt-0.5 text-xs text-muted-foreground/70">{cfg.stat_caption}</span>
      )}
    </>
  )

  const layout = cn(
    // `py-6` rather than something more generous: a KPI tile is read in a row of
    // four, and the padding is what makes that row tall, not the number.
    'flex flex-col justify-center py-6 px-4',
    alignItemsClass(align), alignClass(align),
    !cfg.accent && 'text-foreground',
  )

  // A KPI that answers "what are these 47 rows?" is worth a click. Only when
  // the author configured a drill target — otherwise the tile stays inert.
  return openTarget
    ? (
      <button type="button" onClick={openTarget} className={cn(layout, 'w-full hover:bg-muted/20 transition-colors')}>
        {body}
      </button>
    )
    : <div className={layout}>{body}</div>
}

const STAT_SIZE_CLASS = { sm: 'text-3xl', md: 'text-4xl', lg: 'text-6xl' } as const

/** Render a KPI number. `compact` ("12.4K") is what keeps a 4-up row from
 *  wrapping on large tables. */
function formatStat(n: number, fmt?: 'number' | 'compact' | 'currency' | 'percent'): string {
  switch (fmt) {
    case 'compact':
      return new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(n)
    case 'currency':
      return formatCurrency(n)
    case 'percent':
      return `${n.toLocaleString()}%`
    default:
      return n.toLocaleString()
  }
}

// ── Period-over-period delta ─────────────────────────────────────────────────

const PERIOD_LABEL: Record<DeltaPeriod, string> = {
  week: 'vs. last week',
  month: 'vs. last month',
  quarter: 'vs. last quarter',
  year: 'vs. last year',
}

const PERIOD_START = { week: startOfWeek, month: startOfMonth, quarter: startOfQuarter, year: startOfYear }
const PERIOD_BACK = { week: subWeeks, month: subMonths, quarter: subQuarters, year: subYears }

/** The two windows a delta compares: this period so far, and the *same slice*
 *  of the period before it. Comparing a half-finished month against a whole
 *  one would report a collapse every month, so the previous window is cut to
 *  the elapsed length rather than taken entire. */
function periodWindows(period: DeltaPeriod, now: Date) {
  const start = PERIOD_START[period](now)
  const prevStart = PERIOD_BACK[period](start, 1)
  const elapsed = now.getTime() - start.getTime()
  return {
    current: [start, now] as const,
    previous: [prevStart, new Date(prevStart.getTime() + elapsed)] as const,
  }
}

/** "▲ 12% vs. last month", computed from two counts over a date field — the
 *  thing `stat_caption` could only claim. Renders nothing at all unless the
 *  author named a date field, and nothing when the previous period was empty
 *  (every number is "up ∞%" against zero, which tells the reader nothing). */
function DeltaBadge({
  orgId, tableId, dateField, period = 'month', className,
}: {
  orgId: string
  tableId?: string
  dateField?: string
  period?: DeltaPeriod
  className?: string
}) {
  const enabled = !!tableId && !!dateField
  // Anchored to the hour: a millisecond-precise `now` would make the query key
  // unique on every render and refetch both counts forever.
  const now = useMemo(() => {
    const d = new Date()
    d.setMinutes(0, 0, 0)
    return d
  }, [])
  const windows = useMemo(() => periodWindows(period, now), [period, now])

  const rangeFilter = (from: Date, to: Date): ColumnFilter[] => [
    { col: dateField!, op: 'between', value: from.toISOString(), value2: to.toISOString() },
  ]

  const { data: current } = useQuery({
    queryKey: ['delta', tableId, dateField, 'current', windows.current[0].toISOString(), windows.current[1].toISOString()],
    queryFn: () => tablesApi.listRecords(orgId, tableId!, { page_size: 1, filters: rangeFilter(...windows.current) }),
    enabled,
    staleTime: 60_000,
  })
  const { data: previous } = useQuery({
    queryKey: ['delta', tableId, dateField, 'previous', windows.previous[0].toISOString(), windows.previous[1].toISOString()],
    queryFn: () => tablesApi.listRecords(orgId, tableId!, { page_size: 1, filters: rangeFilter(...windows.previous) }),
    enabled,
    staleTime: 60_000,
  })

  if (!enabled || current == null || previous == null) return null
  const before = previous.total
  if (!before) return null

  const pct = Math.round(((current.total - before) / before) * 100)
  const flat = pct === 0
  const up = pct > 0
  const Arrow = up ? TrendingUp : TrendingDown

  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 text-xs font-medium',
        flat ? 'text-muted-foreground' : up ? 'text-emerald-600 dark:text-emerald-400' : 'text-rose-600 dark:text-rose-400',
        className,
      )}
    >
      {!flat && <Arrow className="h-3 w-3" />}
      {flat ? 'No change' : `${Math.abs(pct)}%`}
      <span className="font-normal text-muted-foreground/70">{PERIOD_LABEL[period]}</span>
    </span>
  )
}

// ── stat_group ───────────────────────────────────────────────────────────────

const STAT_GROUP_COLS: Record<number, string> = {
  1: 'grid-cols-1',
  2: 'grid-cols-1 sm:grid-cols-2',
  3: 'grid-cols-1 sm:grid-cols-3',
  4: 'grid-cols-2 lg:grid-cols-4',
}

/** One KPI inside a `stat_group`. Its own component because each tile counts
 *  its own source, and hooks can't be called in a loop from the parent. */
function StatTile({ orgId, stat, widgetId }: { orgId: string; stat: StatDef; widgetId: string }) {
  const { count, isLoading } = useStatValue(
    orgId,
    {
      sourceType: stat.source_type, tableId: stat.table_id, viewId: stat.view_id,
      filters: stat.filters, aggregate: stat.aggregate, measure: stat.measure,
    },
    widgetId,
  )
  // A fixed `value` wins: it is how a target, a quota or a hand-maintained
  // figure sits in the same strip as the counted ones.
  const value = stat.value ?? count
  const Icon = stat.icon ? PAGE_ICON_MAP[stat.icon] : null

  return (
    <div className="flex flex-col gap-1 rounded-lg border border-border/60 bg-muted/20 px-4 py-3">
      <span className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        {Icon && <Icon className="h-3.5 w-3.5" style={stat.accent ? { color: stat.accent } : undefined} />}
        <span className="truncate">{stat.label}</span>
      </span>
      {isLoading && stat.value == null ? (
        <Skeleton className="h-8 w-20 rounded" />
      ) : (
        <span className="text-2xl font-bold tabular-nums leading-tight" style={accentStyle(stat.accent)}>
          {value == null ? '—' : formatStat(value, stat.format)}
        </span>
      )}
      <DeltaBadge
        orgId={orgId}
        tableId={stat.table_id}
        dateField={stat.delta_date_field}
        period={stat.delta_period}
      />
      {stat.caption && <span className="text-xs text-muted-foreground/70">{stat.caption}</span>}
    </div>
  )
}

/** The metric strip a page opens with, as one widget.
 *
 *  Four separate `count` widgets only line up if the row that holds them is
 *  packed just so, and each one brings its own 10rem of padding. One widget
 *  owning the whole strip makes the alignment structural. */
function StatGroupWidget({ orgId, widget }: { orgId: string; widget: WidgetDef }) {
  const stats = widget.config?.stats ?? []
  if (!stats.length) {
    return <WidgetEmpty icon={LayoutGrid} message="No metrics configured" hint="Add entries to the widget's `stats` list." />
  }
  return (
    <div className={cn('grid gap-3', STAT_GROUP_COLS[Math.min(stats.length, 4)] ?? STAT_GROUP_COLS[4])}>
      {stats.map((stat, i) => (
        <StatTile key={i} orgId={orgId} stat={stat} widgetId={`${widget.id}:${i}`} />
      ))}
    </div>
  )
}

// ── progress ─────────────────────────────────────────────────────────────────

/** One goal-vs-actual bar. Same `StatDef` as a stat tile, read for its
 *  `target` — so "1,240 of 2,000" can be two counted sources, a count against
 *  a fixed quota, or two constants. */
function ProgressBarRow({ orgId, stat, widgetId }: { orgId: string; stat: StatDef; widgetId: string }) {
  const { count } = useStatValue(
    orgId,
    {
      sourceType: stat.source_type, tableId: stat.table_id, viewId: stat.view_id,
      filters: stat.filters, aggregate: stat.aggregate, measure: stat.measure,
    },
    widgetId,
  )
  const value = stat.value ?? count ?? 0
  const target = stat.target ?? 0
  // Clamped so an over-achieved goal renders a full bar rather than one that
  // overflows its track; the percentage above still reports the real figure.
  const pct = target > 0 ? (value / target) * 100 : 0
  const accent = stat.accent

  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-baseline justify-between gap-2">
        <span className="truncate text-sm text-foreground">{stat.label}</span>
        <span className="shrink-0 text-xs tabular-nums text-muted-foreground">
          {formatStat(value, stat.format)}
          {target > 0 && <> / {formatStat(target, stat.format)} · <span className="font-medium text-foreground">{Math.round(pct)}%</span></>}
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={cn('h-full rounded-full transition-[width] duration-500', !accent && 'bg-primary')}
          style={{ width: `${Math.max(0, Math.min(100, pct))}%`, backgroundColor: accent }}
        />
      </div>
    </div>
  )
}

function ProgressWidget({ orgId, widget }: { orgId: string; widget: WidgetDef }) {
  const items = widget.config?.progress_items ?? []
  if (!items.length) {
    return <WidgetEmpty icon={Target} message="No goals configured" hint="Add entries to the widget's `progress_items` list." />
  }
  return (
    <div className="flex flex-col gap-4">
      {items.map((item, i) => (
        <ProgressBarRow key={i} orgId={orgId} stat={item} widgetId={`${widget.id}:${i}`} />
      ))}
    </div>
  )
}

// ── list / activity ──────────────────────────────────────────────────────────

/** The handful of rows a `list` or `activity` widget shows: sorted and capped
 *  server-side, because "the five most recent deals" should cost five rows,
 *  not the 500-row corpus a chart pulls. */
function useShortList(orgId: string, cfg: WidgetConfig) {
  const tableId = cfg.list_table_id ?? ''
  const sortCol = cfg.list_sort_field || cfg.list_date_field || undefined
  const limit = Math.min(Math.max(cfg.list_limit ?? 5, 1), 25)

  const { data, isLoading, isError } = useQuery({
    queryKey: ['widget-list', tableId, sortCol, cfg.list_sort_dir, limit],
    queryFn: () => tablesApi.listRecords(orgId, tableId, {
      page_size: limit,
      sort_col: sortCol,
      sort_dir: cfg.list_sort_dir ?? 'desc',
    }),
    enabled: !!tableId,
    staleTime: 30_000,
    ...useAutoRefresh(),
  })

  return { rows: (data?.items ?? []) as TableRecord[], isLoading, isError, isUnconfigured: !tableId }
}

/** Read one field off a record for display. Field names come from the layout,
 *  so a renamed column shows as blank rather than `[object Object]`. */
function listFieldText(row: TableRecord, field?: string): string {
  if (!field) return ''
  const v = row[field]
  if (v == null || v === '') return ''
  if (typeof v === 'object') return ''
  return String(v)
}

/** A short record list — "5 most recent deals" — for the collections a page
 *  wants to *show* rather than let the reader work. A data grid for five rows
 *  is a toolbar, a header and 400px of chrome around a handful of values. */
function ListWidget({ orgId, appId, widget }: { orgId: string; appId: string; widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const { rows, isLoading, isError, isUnconfigured } = useShortList(orgId, cfg)
  // Same master-detail wiring a kanban card uses: with `record_page_id` set,
  // a row opens that page at `?record=<id>`; without it the list is inert.
  const openRecord = useOpenRecord(orgId, appId, cfg.record_page_id)

  if (isUnconfigured) {
    return <WidgetEmpty icon={List} message="No table selected" hint="Set `list_table_id` and the field to show as each row's title." />
  }
  if (isLoading) return <Skeleton className="h-24 w-full rounded-lg" />
  if (isError) return <WidgetError message="Couldn't load these records" hint="The table may have been deleted or renamed." />
  if (!rows.length) return <WidgetEmpty message="Nothing here yet" hint="New records show up in this list automatically." />

  return (
    <ul className="divide-y divide-border/60">
      {rows.map((row) => {
        const title = listFieldText(row, cfg.list_title_field) || 'Untitled'
        const meta = listFieldText(row, cfg.list_meta_field)
        const badge = listFieldText(row, cfg.list_badge_field)
        const body = (
          <>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-sm text-foreground">{title}</span>
              {meta && <span className="block truncate text-xs text-muted-foreground">{meta}</span>}
            </span>
            {badge && <StatusChip value={badge} />}
          </>
        )
        return (
          <li key={row.id}>
            {openRecord ? (
              <button
                type="button"
                onClick={() => openRecord(row.id)}
                className="flex w-full items-center gap-3 px-1 py-2 text-left transition-colors hover:bg-muted/30"
              >
                {body}
              </button>
            ) : (
              <div className="flex items-center gap-3 px-1 py-2">{body}</div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

/** Recent activity as the vertical rail from the record panel.
 *
 *  Deliberately reads the app's *own* rows (a table with a timestamp field)
 *  rather than the audit log: the audit endpoints need an authenticated admin,
 *  and this widget has to render identically in the anonymous Published
 *  Portal. "What happened lately" in an app is usually its own records anyway. */
function ActivityWidget({ orgId, widget }: { orgId: string; widget: WidgetDef }) {
  const cfg = widget.config ?? {}
  const { rows, isLoading, isError, isUnconfigured } = useShortList(orgId, cfg)

  if (isUnconfigured) {
    return <WidgetEmpty icon={Clock} message="No table selected" hint="Set `list_table_id` and `list_date_field` to build a timeline." />
  }
  if (isLoading) return <Skeleton className="h-24 w-full rounded-lg" />
  if (isError) return <WidgetError message="Couldn't load this activity" hint="The table may have been deleted or renamed." />
  if (!rows.length) return <WidgetEmpty icon={Clock} message="No activity yet" hint="Recent records appear here as they're created." />

  return (
    <Timeline>
      {rows.map((row, i) => {
        const when = listFieldText(row, cfg.list_date_field)
        const detail = listFieldText(row, cfg.list_meta_field)
        return (
          <TimelineItem
            key={row.id}
            icon={<Clock className="h-3 w-3" />}
            tone={cfg.accent ? 'primary' : 'default'}
            title={listFieldText(row, cfg.list_title_field) || 'Untitled'}
            meta={when ? formatDateTime(when) : undefined}
            last={i === rows.length - 1}
          >
            {detail && <p className="text-xs text-muted-foreground">{detail}</p>}
          </TimelineItem>
        )
      })}
    </Timeline>
  )
}

// ── rich_text ────────────────────────────────────────────────────────────────

/** A narrative block: paragraphs, `-` bullets, `#`/`##` headings and the
 *  inline marks above. The `text` widget renders one plain string and prints
 *  HTML literally, which is why an explanation on a page used to need a custom
 *  section. This is that explanation, in the standard vocabulary. */
function RichTextWidget({ widget }: { widget: WidgetDef }) {
  const source = widget.config?.rich_text ?? ''
  if (!source.trim()) {
    return <WidgetEmpty icon={AlignLeft} message="Nothing written yet" hint="Set the widget's `rich_text` to Markdown-style text." />
  }
  return <MarkdownText text={source} paragraphPerLine className="text-sm leading-relaxed text-muted-foreground" />
}

// ── Tabs container ───────────────────────────────────────────────────────────

/**
 * The one widget that holds other widgets: a strip of panel buttons over a
 * stack of ordinary widgets.
 *
 * It exists because a page that needs both "Pipeline" and "Activity" had only
 * two options before — put both on the page and make it long, or split them
 * into real page tabs and lose the shared KPI row above them. Here they sit
 * inside one widget, so everything around it stays put when the panel changes.
 *
 * Children render through `WidgetCard`, the same component rendering this one:
 * a chart in a panel is the same chart it would be on the page, frame and all.
 * That is a deliberate self-reference — function declarations hoist, so no
 * extra module is needed — and it is safe because nesting is capped at one
 * level (`_build_tab_panels` rejects a `tabs` inside a `tabs`).
 *
 * The active panel is local state, so the page's cross-filter survives a panel
 * switch: the provider lives above this widget and nothing here remounts it.
 */
function TabsWidget({ widget, orgId, appId }: { widget: WidgetDef; orgId: string; appId: string }) {
  const panels = widget.config?.panels ?? []
  const [activeId, setActiveId] = useState<string | null>(null)
  const active = panels.find((p) => p.id === activeId) ?? panels[0]

  if (!panels.length) {
    return (
      <WidgetEmpty
        icon={LayoutGrid}
        message="No panels yet"
        hint="A tabs widget holds one or more panels, each with its own widgets."
      />
    )
  }

  return (
    <div className="flex flex-col min-h-0 flex-1">
      <div className="flex items-center gap-0.5 border-b border-border mb-3 shrink-0">
        {panels.map((panel) => (
          <button
            key={panel.id}
            onClick={() => setActiveId(panel.id)}
            className={cn(
              'px-3 py-1.5 text-xs border-b-2 transition-colors',
              panel.id === active?.id
                ? 'border-primary text-primary font-medium'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {panel.label}
          </button>
        ))}
      </div>
      {/* Full-width stack, not a grid: the panel is already one cell of the
          page's grid, and nesting a second one inside it reads as a bug. */}
      <div className="flex flex-col gap-3 min-h-0 flex-1">
        {(active?.widgets ?? []).map((child) => (
          <WidgetCard key={child.id} widget={child} orgId={orgId} appId={appId} />
        ))}
      </div>
    </div>
  )
}

// ── Widget wrapper card ──────────────────────────────────────────────────────

const MAXIMIZABLE_WIDGET_TYPES = new Set(['table', 'kanban', 'schedule', 'chart', 'timesheet', 'map', 'section'])

export function WidgetCard({ widget, orgId, appId, id, maximizable, fill }: {
  widget: WidgetDef; orgId: string; appId: string; id?: string; maximizable?: boolean
  /** True when this card IS one cell of a page row, so it should fill that
   *  cell's height and sit level with its neighbours. See `fillsCell`. */
  fill?: boolean
}) {
  const { data: tableInfo } = useQuery({
    queryKey: ['table', widget.source_id],
    queryFn: () => tablesApi.get(orgId, widget.source_id),
    staleTime: 60_000,
    enabled: widget.type === 'table' && !!widget.source_id,
  })
  const title = widget.type === 'table' && tableInfo
    ? (tableInfo.display_name || tableInfo.name)
    : widget.title

  const [maximized, setMaximized] = useState(false)
  const showMaximize = !!maximizable && MAXIMIZABLE_WIDGET_TYPES.has(widget.type)
  const chrome = widgetChrome(widget)

  // A Short/Tall/Full preset gives the card a height to fill, so the body has
  // to fill it and scroll — otherwise the content keeps sitting at its own
  // height and the preset shows up as dead space below it rather than as a
  // size. The types further down that already flex (chart, map, section,
  // data_grid, agent, tabs) handle their own case; this is for the ones whose
  // body is a plain padded block. On 'auto' it stays empty and nothing changes.
  const bodyFill = isFixedHeight(widget) || isStretchHeight(widget)
    ? 'flex-1 min-h-0 overflow-auto'
    : ''

  // `config.visible_to_roles`. The page shells already drop gated cells so a
  // hidden row collapses; this is the backstop for every other caller —
  // a `tabs` panel, the published portal's own grid — and it only asks the
  // server anything when the widget is actually gated. Same query key as the
  // page's, so it costs one request per page, not one per widget.
  const gate = widgetRoleGate(widget)
  const { data: viewer, isPending: viewerPending } = useQuery({
    queryKey: ['my-membership', appId],
    queryFn: () => membersApi.myMembership(appId),
    enabled: gate.length > 0 && !!appId,
    staleTime: 60_000,
    retry: false,
  })
  const hiddenByRole = gate.length > 0 && (viewerPending || !roleAllows(gate, viewer))

  useEffect(() => {
    if (!maximized) return
    const handler = (e: KeyboardEvent) => { if (e.key === 'Escape') setMaximized(false) }
    document.addEventListener('keydown', handler)
    // Lock background scroll while maximized
    const prevOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      document.removeEventListener('keydown', handler)
      document.body.style.overflow = prevOverflow
    }
  }, [maximized])

  if (hiddenByRole) return null

  return (
    // `config.refresh_seconds` for this widget's own data queries, nested inside
    // the page-level provider so an unset widget inherits the page's cadence.
    <WidgetRefreshProvider seconds={(widget.config as { refresh_seconds?: number } | undefined)?.refresh_seconds}>
      {maximized && (
        <div className="fixed inset-0 z-40 bg-black/60 backdrop-blur-sm" onClick={() => setMaximized(false)} />
      )}
    <div
      id={id}
      className={maximized
        ? 'fixed inset-4 z-50 rounded-lg border border-border bg-card overflow-auto flex flex-col shadow-2xl'
        : cn(
            // Visualisations and KPI tiles sit on the card surface by default;
            // everything else is frameless unless the author asked for a frame.
            // `widgetFrame` owns that call — see widgetPresentation.ts. `group`
            // lets the maximize affordance live outside the title bar, so a
            // widget with no chrome at all is still maximizable.
            'group relative overflow-hidden flex flex-col',
            frameClass(widget),
            // The grid cell already stretches to the tallest widget in the row;
            // without this the card inside it stops at its own content and the
            // row ends ragged. Self-sized types opt out — see `fillsCell`.
            fill && fillsCell(widget) && 'h-full',
            { 1: 'col-span-1', 2: 'col-span-2', 3: 'col-span-3', 4: 'col-span-4' }[widget.col_span] ?? 'col-span-4',
            // row_height presets, including the rule that a self-sized widget
            // (a KPI tile, a divider) ignores them — see `rowHeightClass`.
            rowHeightClass(widget),
          )}
      /* `config.border_color` / `config.bg_color`, when set. Skipped while
         maximized — the overlay keeps the card surface deliberately, so the
         focused widget reads as a modal rather than a tinted tile. */
      style={maximized ? undefined : frameStyle(widget)}
    >
      {/* A widget is frameless unless the author asked for a title
          (`config.chrome: 'header'`). When it does render, the title is just
          text — no filled strip, no bottom rule, no type icon, and no
          `{widget.type}` badge (that was a developer detail printed in the end
          user's face). Types that surface their own name — the data grid's
          toolbar — or that are a single tile never chrome at all; see
          widgetPresentation.ts. */}
      {chrome === 'header' && !!title?.trim() && (
        <div className={cn('flex items-center gap-2 shrink-0', headerPadClass(widget))}>
          <span className="text-sm font-medium text-foreground truncate">{title}</span>
        </div>
      )}
      {/* Maximize lives on the card, not in the title bar, so it survives a
          widget with no chrome. Always visible once maximized, so there is a
          way back out. */}
      {showMaximize && (
        <button
          onClick={() => setMaximized((m) => !m)}
          className={cn(
            'absolute top-1 right-1 z-10 p-1 rounded bg-card/80 backdrop-blur-sm text-muted-foreground',
            'hover:text-foreground hover:bg-muted/50 transition-opacity',
            maximized ? 'opacity-100' : 'opacity-0 group-hover:opacity-100 focus-visible:opacity-100',
          )}
          title={maximized ? 'Minimize (Esc)' : 'Maximize'}
        >
          {maximized ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
        </button>
      )}
      {widget.type === 'text' ? (
        <div className={padClass(widget)}><TextWidget widget={widget} /></div>
      ) : widget.type === 'divider' ? (
        <DividerWidget widget={widget} />
      ) : widget.type === 'spacer' ? (
        <SpacerWidget widget={widget} />
      ) : widget.type === 'image' ? (
        <div className={padClass(widget)}><ImageWidget widget={widget} /></div>
      ) : widget.type === 'rich_text' ? (
        <div className={padClass(widget)}><RichTextWidget widget={widget} /></div>
      ) : widget.type === 'count' ? (
        <CountWidget orgId={orgId} appId={appId} widget={widget} />
      ) : widget.type === 'stat_group' ? (
        <div className={padClass(widget)}><StatGroupWidget orgId={orgId} widget={widget} /></div>
      ) : widget.type === 'progress' ? (
        <div className={padClass(widget)}><ProgressWidget orgId={orgId} widget={widget} /></div>
      ) : widget.type === 'list' ? (
        <div className={cn(padClass(widget), bodyFill)}><ListWidget orgId={orgId} appId={appId} widget={widget} /></div>
      ) : widget.type === 'activity' ? (
        <div className={cn(padClass(widget), bodyFill)}><ActivityWidget orgId={orgId} widget={widget} /></div>
      ) : widget.type === 'filter_bar' ? (
        <div className={padClass(widget)}><FilterBarWidget orgId={orgId} widget={widget} /></div>
      ) : widget.type === 'tabs' ? (
        <div className={cn('flex flex-col min-h-0 flex-1', padClass(widget))}>
          <TabsWidget widget={widget} orgId={orgId} appId={appId} />
        </div>
      ) : widget.type === 'link' ? (
        <LinkWidget orgId={orgId} appId={appId} widget={widget} />
      ) : widget.type === 'action' ? (
        <ActionWidget orgId={orgId} appId={appId} widget={widget} />
      ) : widget.type === 'agent' ? (
        <div className={cn('flex flex-col flex-1 min-h-0', !widget.row_height || widget.row_height === 'auto' ? 'h-[480px]' : '')}>
          <AgentChatWidget
            orgId={orgId}
            appId={appId}
            agentId={widget.source_id}
            runtimeId={(widget.config as { runtime_id?: string } | undefined)?.runtime_id ?? null}
          />
        </div>
      ) : widget.type === 'kanban' ? (
        // One overflow rule, not two: `overflow-auto` when the card is bounded
        // covers the board's horizontal scroll as well as the new vertical one.
        <div className={cn(padClass(widget), bodyFill || 'overflow-x-auto')}>
          <KanbanWidget orgId={orgId} appId={appId} widget={widget} />
        </div>
      ) : widget.type === 'schedule' ? (
        <div className={cn(padClass(widget), bodyFill)}>
          <ScheduleWidget orgId={orgId} appId={appId} widget={widget} />
        </div>
      ) : widget.type === 'chart' ? (
        // `flex-auto`, not `flex-1`: the basis stays the chart's own height, so
        // a card nothing is stretching sizes exactly as it did before, and only
        // the slack from a taller neighbour reaches the plot area.
        <div className={cn('flex flex-col flex-auto min-h-0', padClass(widget))}>
          <ChartWidget orgId={orgId} appId={appId} widget={widget} fill={fill || maximized} />
        </div>
      ) : widget.type === 'map' ? (
        // `flex-1` + inline height collapses to 0 in a content-sized flex column,
        // so use a definite height for 'auto' and only fall back to flex-fill
        // when the card has an explicit row-height preset.
        //
        // Maximized is the exception and has to come first: the card is then a
        // full-screen `fixed inset-4` flex column, and the 'auto' preset's fixed
        // 400px would survive into it — the frame goes full-screen while the map
        // stays a 400px letterbox with dead card below. Fill it instead, the
        // same way the chart and section branches do. Leaflet caches its
        // viewport at init, but `MapAutoResize` observes the container and
        // re-invalidates, so growing the box repaints rather than leaving tiles
        // rendered at the old size.
        <div className={cn(
          maximized
            ? 'flex-1 min-h-0'
            : (!widget.row_height || widget.row_height === 'auto') ? 'h-[400px] shrink-0' : 'flex-1 min-h-0',
        )}>
          <MapDashboardWidget orgId={orgId} appId={appId} widget={widget} />
        </div>
      ) : widget.type === 'timesheet' ? (
        <TimesheetDashboardWidget orgId={orgId} appId={appId} widget={widget} />
      ) : widget.type === 'section' ? (
        <div className={cn(
          'flex flex-col overflow-hidden',
          // When maximized the card is full-screen — fill it so the section's
          // iframe scales vertically. Otherwise 'auto' means auto: the section
          // reports its own content height and the card follows, bounded
          // rather than fixed. (It used to be a flat 480px, because an iframe
          // has no intrinsic height — a short section then sat in ~200px of
          // dead space. Same correction the data_grid branch below already
          // got.) The floor covers a section that never reports; the ceiling
          // stops a long one from pushing the rest of the page off-screen.
          maximized
            ? 'flex-1 min-h-0'
            : (!widget.row_height || widget.row_height === 'auto') ? 'max-h-[760px]' : 'flex-1 min-h-0',
        )}>
          <InlineSectionWidget
            orgId={orgId}
            appId={appId}
            widget={widget}
            autoHeight={!maximized && (!widget.row_height || widget.row_height === 'auto')}
          />
        </div>
      ) : widget.type === 'data_grid' ? (
        // 'auto' means auto: a cap, not a box. The grid sizes itself to its
        // rows (DataGridViewPage switches to stretch-and-scroll past a
        // screenful), so a fixed 520px left a five-row grid sitting in ~400px
        // of dead space. `max-h` still bounds a long grid, and the inner
        // `flex-1 min-h-0` then scrolls within it. The explicit row-height
        // presets keep the old flex-fill behaviour.
        <div className={cn(
          'flex flex-col overflow-hidden',
          (!widget.row_height || widget.row_height === 'auto') ? 'min-h-[220px] max-h-[520px]' : 'flex-1 min-h-0',
        )}>
          <InlineDataGridWidget orgId={orgId} appId={appId} widget={widget} />
        </div>
      ) : (
        <div className={cn(padClass(widget), bodyFill)}>
          {widget.type === 'form' ? (
            <InlineFormWidget orgId={orgId} appId={appId} widget={widget} />
          ) : widget.type === 'table' ? (
            <InlineTableWidget orgId={orgId} appId={appId} widget={widget} />
          ) : (
            <InlineReportWidget orgId={orgId} appId={appId} widget={widget} />
          )}
        </div>
      )}
      <WidgetDrillButton orgId={orgId} appId={appId} widget={widget} />
    </div>
    </WidgetRefreshProvider>
  )
}

// ── Page ────────────────────────────────────────────────────────────────────

export function DashboardViewPage() {
  const { orgId, appId, dashboardId } = useParams<{
    orgId: string; appId: string; dashboardId: string
  }>()
  const navigate = useNavigate()
  const location = useLocation()
  const [activeTabId, setActiveTabId] = useState<string | null>(null)

  const { data: orgRole } = useQuery({
    queryKey: ['my-org-role', orgId],
    queryFn: () => orgsApi.myRole(orgId!),
    enabled: !!orgId,
    staleTime: 30_000,
  })
  const isOrgViewer = orgRole?.role === 'viewer'

  const { data: dashboard, isError: dashboardError } = useQuery({
    queryKey: ['dashboard', dashboardId],
    queryFn: () => dashboardsApi.get(orgId!, appId!, dashboardId!),
    enabled: !!dashboardId,
    staleTime: 0,
  })

  // Who is looking, for `config.visible_to_roles`. One query for the whole page
  // — every widget that needs it reads this same cache entry. A failure leaves
  // `viewer` undefined, which `roleAllows` deliberately treats as "show it":
  // this hides widgets, it is not access control.
  const { data: viewer, isPending: viewerPending } = useQuery({
    queryKey: ['my-membership', appId],
    queryFn: () => membersApi.myMembership(appId!),
    enabled: !!appId,
    staleTime: 60_000,
    retry: false,
  })

  // A stale cross-app id (e.g. leaked by an old export/import bug) must render
  // as not-found — never the other app's page with a live Edit pencil.
  const wrongApp = !!dashboard && !!appId && dashboard.app_id !== appId

  // `isPending` stays true forever on a disabled query, so pair it with the
  // condition that enabled it.
  const gatePending = !!appId && viewerPending

  const previewLayout = (location.state as { previewLayout?: { tabs?: TabDef[] } } | null)?.previewLayout
  const rawLayout = (previewLayout ?? dashboard?.layout ?? dashboard?.published_layout) as
    | ({ tabs?: TabDef[] } & PageLayoutMeta)
    | undefined
  const layout = rawLayout
  const tabs: TabDef[] = layout?.tabs ?? []
  const effectiveTabId = activeTabId ?? tabs[0]?.id
  const rawTab = tabs.find((t) => t.id === effectiveTabId) ?? tabs[0]

  // The header below already prints the page name, so a leading title widget
  // repeating it is dropped at render time — see stripDuplicateTitle. Its
  // subtitle stands in for the page description when the page has none.
  const { tab: activeTab, removed: titleEcho } = useMemo(
    () => stripDuplicateTitle(rawTab, dashboard?.name),
    [rawTab, dashboard?.name],
  )
  const pageDescription = dashboard?.description || titleEcho?.config?.text_secondary || null

  const isCustom = dashboard?.page_kind === 'custom'
  const customContent = (dashboard?.custom_content ?? dashboard?.published_custom_content) ?? null

  // Navigation params handed to the custom page frame, read by the page via
  // Pike.params(). Both transports: Pike.navigate's own `?pp=`, and the native
  // drill params a standard widget writes (`?record=`, `?filters=`) — which is
  // what lets a kanban's `record_page_id` point at an AI-built page.
  const pikeParams = useMemo(
    () => pageParamsFromUrl(new URLSearchParams(location.search)),
    [location.search],
  )

  // Where the user has been among this app's pages. Each crumb stores
  // `pathname + search`, so a drill-down's `?record=` / `?filters=` come back
  // with it. Rooted at the Pages list, which has no history entry of its own
  // when the user arrived by link, so that crumb is pushed rather than stepped
  // back to.
  const trail = useNavTrail(`app:${appId}`, dashboard?.name)
  const pagesPath = `/orgs/${orgId}/apps/${appId}/dashboards`
  const pageCrumbs: Crumb[] = trail[0]?.path === pagesPath
    ? trail
    : [{ path: pagesPath, label: 'Pages' }, ...trail]

  if (dashboardError || wrongApp) {
    return (
      <div className="flex flex-col items-center justify-center py-24 text-center">
        <FileText className="h-10 w-10 text-muted-foreground/20 mb-3" />
        <p className="text-sm font-medium text-muted-foreground">Page not found in this app</p>
        <p className="text-xs text-muted-foreground mt-1">
          It may have been deleted, or the link points at a page in another app.
        </p>
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/dashboards`)}
          className="text-xs text-primary hover:underline mt-2"
        >
          Back to Pages
        </button>
      </div>
    )
  }

  return (
    <AttachmentAppProvider value={appId}>
    <div className="flex flex-col">
      {/* Breadcrumb — how the user got to this page. The arrow below always
          goes to the Pages list; this is the trail, so a record page drilled
          into from a table offers the table back rather than only the list.
          Renders nothing until there is more than one crumb. */}
      <NavTrail
        crumbs={pageCrumbs}
        onNavigate={crumbNavigator(navigate)}
        className="mb-2"
      />
      {/* Header */}
      <div className="flex items-center gap-3 mb-4">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/dashboards`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        {/* An AI-built page draws its own title bar (the generator is required to
            lead with a `pk-toolbar` + `pk-h1`), so a shell heading here would be
            the same name twice. The published portal already omits it for custom
            pages; this keeps the authenticated view consistent with it. */}
        <div className="flex-1">
          {!isCustom && (
            <>
              <h1 className="text-xl font-semibold text-foreground">{dashboard?.name ?? 'Dashboard'}</h1>
              {pageDescription && (
                <p className="text-sm text-muted-foreground mt-0.5">{pageDescription}</p>
              )}
            </>
          )}
        </div>
        {!isOrgViewer && (
          <>
            <button
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/pages/${dashboardId}${isCustom ? '/custom' : ''}`)}
              className="flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
            >
              <Settings2 className="h-3.5 w-3.5" />
              Edit
            </button>
          </>
        )}
      </div>
      {/* Custom (AI-built) page: render the sandboxed HTML/CSS/JS frame. */}
      {isCustom ? (
        <div className="h-[calc(100vh-10rem)] rounded-lg border border-border overflow-hidden bg-background">
          <CustomPageFrame content={customContent} orgId={orgId!} appId={appId!} title={dashboard?.name} params={pikeParams} targetId={dashboardId} />
        </div>
      ) : (
      <>
      {/* Tab bar */}
      {tabs.length > 1 && (
        <div className="flex items-center gap-0.5 border-b border-border mb-5">
          {tabs.map((tab) => (
            <button
              key={tab.id}
              onClick={() => setActiveTabId(tab.id)}
              className={`px-4 py-2 text-sm border-b-2 transition-colors ${
                tab.id === effectiveTabId
                  ? 'border-primary text-primary font-medium'
                  : 'border-transparent text-muted-foreground hover:text-foreground'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>
      )}

      {/* Widgets. The provider holds the page's active chart selection and
          renders the chip bar above the grid; keying it on the tab drops the
          selection when the user switches tabs. */}
      {/* The page's default auto-refresh cadence. Each WidgetCard nests its own
          provider inside this one, so a widget-level `refresh_seconds` wins and
          everything else inherits the page's. */}
      <WidgetRefreshProvider seconds={rawLayout?.refresh_seconds}>
      <CrossFilterProvider key={effectiveTabId} orgId={orgId!}>
      {!activeTab || (!activeTab.rows?.length && !activeTab.widgets?.length) ? (
        <div className="flex flex-col items-center justify-center py-24 text-center">
          <FileText className="h-10 w-10 text-muted-foreground/20 mb-3" />
          <p className="text-sm font-medium text-muted-foreground">This tab has no widgets yet</p>
          <button
            onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/pages/${dashboardId}`)}
            className="text-xs text-primary hover:underline mt-2"
          >
            Open Builder to add widgets
          </button>
        </div>
      ) : activeTab.rows ? (
        <div className={cn('space-y-4', activeTab.rows.some((r) => r.cells?.some((c) => isStretchHeight(c.widget))) && 'flex flex-col flex-1 min-h-0')}>
          {activeTab.rows.map((row: RowDef) => {
            // Role-gated cells drop out here rather than inside WidgetCard, so a
            // row whose widgets are all hidden collapses instead of leaving the
            // gap where a band used to be.
            const cells = visibleRowCells(row, viewer, gatePending)
            if (!cells) return null
            const hasFull = cells.some((c) => isStretchHeight(c.widget))
            const layout = rowLayout(row)
            return (
            <div key={row.id} className={layout.gridClass + ' gap-4' + (hasFull ? ' flex-1 min-h-0' : '')}>
              {cells.map((cell: CellDef) => (
                // A full-page widget spans the row regardless of its own width —
                // so `col-span-full` replaces the span class rather than joining
                // it, or the two would fight at `md`.
                <div key={cell.id} className={isStretchHeight(cell.widget) ? 'col-span-full flex flex-col min-h-0' : (layout.spanClass(cell) || undefined)}>
                  {cell.widget && <WidgetCard widget={{ ...cell.widget, col_span: 4 }} orgId={orgId!} appId={appId!} fill />}
                </div>
              ))}
            </div>
            )
          })}
        </div>
      ) : (
        <div className={rowGridClass(4) + ' gap-4'}>
          {(activeTab.widgets ?? [])
            .filter((widget: WidgetDef) => {
              const gate = widgetRoleGate(widget)
              return gate.length === 0 ? true : !gatePending && roleAllows(gate, viewer)
            })
            .map((widget: WidgetDef) => (
              <WidgetCard key={widget.id} widget={widget} orgId={orgId!} appId={appId!} fill />
            ))}
        </div>
      )}
      </CrossFilterProvider>
      </WidgetRefreshProvider>
      </>
      )}
    </div>
    </AttachmentAppProvider>
  )
}
