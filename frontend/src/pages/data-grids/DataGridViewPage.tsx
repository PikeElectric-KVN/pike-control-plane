import { useState, useMemo, useEffect } from 'react'
import { useNavigate, useParams, useLocation } from 'react-router-dom'
import { useQuery, useQueries, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft, Grid3x3, Settings, Trash2, Search, X, Filter, ArrowUp, ArrowDown, ChevronsUpDown,
  Save, BookmarkCheck, Star, GripVertical, Columns3, Eye, EyeOff, Download, Upload, FileText,
  CheckCircle2, AlertCircle, Pencil, Check, ShieldCheck, Plus, ChevronsLeft, ChevronsRight,
  ChevronLeft, ChevronRight, RefreshCw, Copy, ExternalLink, Lock, Sigma, Undo2, Keyboard,
} from 'lucide-react'
import { useRef, useLayoutEffect } from 'react'
import {
  DndContext, PointerSensor, useSensor, useSensors, closestCenter,
  type DragEndEvent,
} from '@dnd-kit/core'
import {
  SortableContext, horizontalListSortingStrategy, verticalListSortingStrategy, useSortable, arrayMove,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { dataGridsApi, type ColumnOverride } from '@/api/dataGrids'
import { tablesApi } from '@/api/tables'
import {
  corpusQueryKey, CORPUS_LIMIT, resolveRecords,
  offlineCreateRecord, offlineUpdateRecord, offlineDeleteRecord,
} from '@/lib/offlineRecords'
import { useOnlineStatus } from '@/hooks/useOnlineStatus'
import { toast } from '@/components/ui/toaster'
import { fieldsApi } from '@/api/fields'
import { formsApi } from '@/api/forms'
import { savedViewsApi } from '@/api/savedViews'
import { designerApi } from '@/api/designer'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { FormPopupModal } from '@/components/tables/FormPopupModal'
import { SvgCell, FileCell } from '@/components/tables/FileAttachmentTools'
import { LookupCell, LookupDisplay, MultiLookupCell, MultiLookupDisplay } from '@/components/ui/LookupCell'
import { StatusChip } from '@/components/ui/status-chip'
import { SkeletonRows } from '@/components/ui/skeleton'
import { EmptyState } from '@/components/ui/empty-state'
import { DateCellEditor } from '@/components/ui/DateCellEditor'
import { editTextForDate, editTextForDateTime, parseDateText, parseDateTimeText, toIsoDate, toIsoDateTime } from '@/utils/dateParse'
import { lookupsApi, type LookupOption } from '@/api/lookups'
import { RelationPickerCell, RelationDisplay } from '@/components/ui/RelationPickerCell'
import { UserPickerCell, UserDisplay } from '@/components/ui/UserPickerCell'
import { USER_ID_SYSTEM_COLUMNS } from '@/utils/constants'
import { resolveDefaultValue } from '@/utils/defaults'
import { isUserReference, userAutoFillPatch } from '@/utils/formDefaults'
import { asRenderedField, fillEntriesOf, linkFillPatch, linkOf } from '@/utils/links'
import { recordPagePath } from '@/utils/recordLabels'
import { useAuthStore } from '@/store/authStore'
import { formatDate, formatDateTime, formatNumber, formatCurrency, formatPercent } from '@/utils/formatters'
import { cn } from '@/utils/cn'
import type { TableRecord, TableSavedView, SavedViewConfig } from '@/types'
import type { ColumnFilter, ColumnAggregate } from '@/types/savedView'
import { decodeFilterParam, FILTER_PARAM } from '@/utils/crossFilter'
import { ColumnFilterControl, describeFilter } from '@/components/tables/ColumnFilterControl'
import { InitialsAvatar, TypedValue } from '@/components/tables/cellDisplay'
import {
  looksLowCardinality, resolveColumnLabel, sniffTextKind, type DisplayStyle,
} from '@/utils/cellDisplay'
import { useDebounced } from '@/hooks/useDebounced'
import { computeLookupMatches } from '@/utils/lookupSearch'
import { useAppPermissions } from '@/hooks/useAppPermissions'

// System/audit columns that never hold a user-editable inline editor — skipped
// when Tab navigates between cells.
const SYSTEM_AUDIT_COLUMNS = new Set([
  'id', 'created_at', 'updated_at', 'created_by', 'updated_by', 'created_on', 'updated_on',
])

/** An unsaved new record living entirely client-side. Nothing is POSTed until
 *  the row passes required-field validation and commits (row exit / Save /
 *  Save all, depending on the grid's save mode) — so a half-filled row can
 *  never leave a stub record behind on the server. */
interface StagedRow {
  /** Synthetic id (`staged-…`) used wherever a record id is expected
   *  (selection, editing, Tab traversal) until the server assigns a real one. */
  tempId: string
  values: Record<string, unknown>
  /** Render position: directly under this record id, or 'top' (Add record). */
  anchorId: string | 'top'
  /** Per-column messages from the last failed validation (cleared on edit). */
  errors?: Record<string, string>
  saving?: boolean
}

/** Stable empty list so "no host filters" never changes identity per render. */
const NO_FILTERS: ColumnFilter[] = []

const isStagedId = (id: string) => id.startsWith('staged-')

const newStagedId = () =>
  `staged-${typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `${Date.now()}-${Math.round(Math.random() * 1e9)}`}`

/** Column types that hold a number. Drives both the footer aggregates (only
 *  these columns can carry one) and paste coercion (only these parse pasted
 *  text as a number). */
const NUMERIC_FIELD_TYPES = new Set([
  'number', 'decimal', 'real', 'double_precision', 'bigint', 'smallint', 'currency', 'percent',
])

/** Footer aggregate cycle. `null` is a real state — "no total on this column" —
 *  so clicking through always gets back to off. */
const AGG_CYCLE: (ColumnAggregate | null)[] = [null, 'sum', 'avg', 'count']
const AGG_LABEL: Record<ColumnAggregate, string> = { sum: 'Sum', avg: 'Avg', count: 'Count' }

/** Effective type of a grid column — the grid's per-column override wins over
 *  the field's native type, the same precedence renderCell uses. */
const colTypeOf = (field: FieldLite, override: ColumnOverride) =>
  (override.field_type_override as string) || field.field_type

/** One row of the table body: a fetched record, a pinned overlay copy of a
 *  just-saved record the current fetch doesn't contain, or a staged new row. */
type DisplayRow =
  | { kind: 'record' | 'pinned'; record: TableRecord }
  | { kind: 'staged'; staged: StagedRow }

interface FieldLite {
  id: string
  name: string
  label: string | null
  field_type: string
  /** For a native lookup field, the bound lookup id lives in `formula`. */
  formula?: string | null
  /** Target table for a relation/Table-Link column. Present when the column
   *  is a physical relation (FK); used to render a record-picker when the
   *  grid overrides the column to `relation`. */
  related_table_id?: string | null
  /** Per-column attachment storage mode (file/svg columns). */
  attachment_storage?: 'blob' | 'embedded' | null
}

interface DataGridViewPageProps {
  /** When provided, the component skips useParams and renders the named
   *  grid embedded inside another surface (a Page widget, the Published
   *  Portal, etc.). When omitted, it behaves as a top-level route. */
  gridId?: string
  orgId?: string
  appId?: string
  /** Embedded mode hides the back button and shrinks the chrome so the
   *  widget container can size itself. Toolbar features (search, filter,
   *  views, columns, import / export, refresh, pagination, add record,
   *  bulk select, save modes) stay identical. */
  embedded?: boolean
  /** When set together, the grid only shows rows where
   *  `<parentFkColumn> === <parentRecordId>`. Used by Form attachments to
   *  show related records scoped to the form's parent record. The filter
   *  is force-injected and the corresponding column is hidden from the
   *  column-filter UI so users can't accidentally widen the scope. */
  parentRecordId?: string
  parentFkColumn?: string
  /** Hides the grid's header (title, badges, Rules/Configure/Export/Import
   *  buttons). Form attachments render their own label band above the grid,
   *  so the built-in header is redundant there. Filter row + table body
   *  stay visible. */
  hideHeader?: boolean
  /** Master-detail: when set, each saved row gets a leading "open record"
   *  button that hands the row id back to the host so it can navigate to the
   *  record page. Deliberately a gutter affordance rather than a row-click
   *  handler — the grid is inline-editable, so clicking a cell must keep
   *  selecting/editing it. Omit to render no gutter at all. */
  onOpenRecord?: (recordId: string) => void
  /** Conditions force-injected by the host (a chart cross-filter on a
   *  dashboard). ANDed with — and taking precedence over — the user's own
   *  filter row, shown as locked chips, and never written into a saved view.
   *  Same `ColumnFilter[]` shape the records endpoint takes. */
  externalFilters?: ColumnFilter[]
  /** Fired whenever the number of rows the grid is showing changes. Lets a
   *  host render a row-count badge without duplicating the records query. */
  onRecordCountChange?: (count: number) => void
  /** The parent record doesn't exist yet. The grid skips its records query,
   *  renders staged rows only, and never POSTs them — the host owns the
   *  commit, once it has a parent id to attach them to. Per-cell validation
   *  still runs, so required/unique problems surface before submit. */
  deferCreate?: boolean
  /** Fired on every staged-row change while `deferCreate` is set. Values are
   *  keyed by column name and carry no FK — the host adds that at commit. */
  onStagedRowsChange?: (rows: Record<string, unknown>[]) => void
  /** Rows to stage as soon as the grid mounts, keyed by column name. Used by a
   *  form retrying child rows that failed their first save: they come back as
   *  ordinary staged rows the user can fix and commit through the grid's own
   *  Save. Seeded once per mount — change the element's `key` to re-seed. */
  initialStagedRows?: Record<string, unknown>[]
}

/** The two leading gutter columns — open-record and select — carry no padding
 *  of their own, so whichever one comes first sat flush against the table
 *  border while every data column is indented `px-3`. Whichever leads gets the
 *  same inset; the other keeps its bare centring. Which one that is depends on
 *  `showOpenCol`, so the pair is resolved once per render (`gutterClasses`). */
const GUTTER_CELL = 'text-center'
const GUTTER_LEAD = 'pl-3 text-center'

function gutterClasses(showOpenCol: boolean): { open: string; select: string } {
  return showOpenCol
    ? { open: GUTTER_LEAD, select: GUTTER_CELL }
    : { open: GUTTER_CELL, select: GUTTER_LEAD }
}

export function DataGridViewPage(props: DataGridViewPageProps = {}) {
  const params = useParams<{ orgId: string; appId: string; gridId: string }>()
  const orgId = props.orgId ?? params.orgId
  const appId = props.appId ?? params.appId
  const gridId = props.gridId ?? params.gridId
  const embedded = !!props.embedded
  const parentRecordId = props.parentRecordId
  const parentFkColumn = props.parentFkColumn
  const hideHeader = !!props.hideHeader
  // Every saved row can be opened: on its record page by default (the
  // standard drill-down), or wherever the host sends it (a custom record
  // page). Not in the published portal, which has no record-page route.
  const inPortal = typeof window !== 'undefined' && window.location.pathname.startsWith('/published/')
  const onOpenRecord = props.onOpenRecord ?? (inPortal ? undefined : (rid: string) => {
    if (grid?.table_id && orgId) navigate(recordPagePath(orgId, appId, grid.table_id, rid))
  })
  const showOpenCol = !!onOpenRecord
  const deferCreate = !!props.deferCreate
  const onRecordCountChange = props.onRecordCountChange
  const onStagedRowsChange = props.onStagedRowsChange
  const navigate = useNavigate()
  const location = useLocation()
  // Conditions the host owns: an embedded grid on a dashboard follows that
  // page's chart selection, so the user can't edit them here — clearing one
  // would leave the grid out of sync with the chart that published it.
  const externalFilters = props.externalFilters?.length ? props.externalFilters : NO_FILTERS
  const qc = useQueryClient()
  const isOnline = useOnlineStatus()
  const [page, setPage] = useState(1)
  // `seed` = the printable character that opened the editor (typing on a
  // selected cell starts a fresh draft from that char instead of the value).
  const [editingCell, setEditingCell] = useState<{ recordId: string; column: string; seed?: string } | null>(null)
  // Select-then-edit: single click selects a cell (focus ring, Ctrl+C copies,
  // typing/Enter/F2/dblclick edits) — the AG Grid / Excel interaction model.
  const [selectedCell, setSelectedCell] = useState<{ recordId: string; column: string } | null>(null)
  // Fixed end of a multi-cell selection. `selectedCell` is always the moving
  // end (the one that keeps the focus ring and that arrows move); the anchor
  // is pinned by the first Shift+Click / Shift+Arrow and cleared by any plain
  // selection. Null = the selection is exactly one cell.
  const [selectionAnchor, setSelectionAnchor] = useState<{ recordId: string; column: string } | null>(null)
  const selectedTdRef = useRef<HTMLTableCellElement | null>(null)
  const [cellDraft, setCellDraft] = useState<string>('')
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string | null; column?: string } | null>(null)

  // ── User-controlled state that the saved view can hydrate ─────────────────
  const [globalSearch, setGlobalSearch] = useState('')
  const [showFilterRow, setShowFilterRow] = useState(false)
  // One condition per filtered column, ANDed server-side. Replaces the old
  // `{col: text}` dict — which the backend could only honour one entry of.
  // A drill-down lands here with `?filters=`. Those seed the user's own filter
  // row (once, on mount) rather than being locked: there's no host to stay in
  // sync with on a top-level route, so the conditions must stay removable.
  const [colFilters, setColFilters] = useState<ColumnFilter[]>(
    () => (props.embedded ? [] : decodeFilterParam(new URLSearchParams(location.search).get(FILTER_PARAM))),
  )
  const [sortCol, setSortCol] = useState<string | null>(null)
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')
  // Locally-controlled column order (field names). Initialised from the
  // configured saved view's `col_order` (translated to names) or from the
  // grid's column_overrides.sort_order. Persists when the user saves a view.
  const [colOrder, setColOrder] = useState<string[]>([])
  // Live column widths keyed by field name. Initialised from the active
  // saved view's `col_widths`, hydrated lazily from grid override widths,
  // and updated as the user drags the resize handle on each header. Saved
  // back into the view's `col_widths` when the user clicks Save view.
  const [colWidths, setColWidths] = useState<Record<string, number>>({})
  // Locally-hidden columns (in addition to grid.column_overrides[name].hidden
  // which is configured at the grid level). Initialised from the active
  // view's `hidden_cols`. Persists into the saved view on save.
  const [hiddenCols, setHiddenCols] = useState<Set<string>>(new Set())
  // Per-column footer aggregate, keyed by field name. Only numeric columns
  // can carry one; absent = that column's footer cell stays blank. Hydrated
  // from the active view's `col_aggs` and persisted back on Save view.
  const [colAggs, setColAggs] = useState<Record<string, ColumnAggregate>>({})
  // Which saved view is currently applied. null = the resolved default.
  const [activeViewId, setActiveViewId] = useState<string | null>(null)
  // Save-view modal state
  const [showSaveView, setShowSaveView] = useState(false)
  const [saveViewName, setSaveViewName] = useState('')
  const [saveViewAsDefault, setSaveViewAsDefault] = useState(false)

  // Inline-rename state for the grid's display name (moved here from the
  // table page — each grid carries its own user-facing label now).
  const [editingName, setEditingName] = useState(false)
  const [nameDraft, setNameDraft] = useState('')

  // Bulk-selection state for mass delete. Per-page Set so toggling pages
  // doesn't accidentally apply an old selection to a new page of records.
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())

  // Pending edits buffer for `row` and `batch` save modes. Keyed by
  // recordId → { columnName: value }. In `cell` mode this stays empty
  // (edits commit through updateCellMutation immediately). On row/batch
  // submit, each pending record is sent as a single PATCH.
  const [pending, setPending] = useState<Record<string, Record<string, unknown>>>({})
  // Unsaved NEW rows (see StagedRow). The ref is written synchronously by the
  // single mutator below so blur-commit / Save-click races always read the
  // latest rows, even before React flushes the state update.
  // Rows the host asked us to open with — a form retrying child rows whose
  // first save failed. Seeded in the state initializer so it happens exactly
  // once per mount; hosts change the element's `key` to re-seed.
  const [stagedRows, setStagedRows] = useState<StagedRow[]>(() =>
    (props.initialStagedRows ?? []).map((values) => ({
      tempId: newStagedId(),
      // Same FK seed `addStagedRow` does. These rows bypass it (they're built
      // straight into state), and by the time a form hands back rows whose
      // first save failed the parent DOES exist — without this the retry would
      // save an orphan.
      values: parentRecordId && parentFkColumn && !deferCreate
        ? { [parentFkColumn]: parentRecordId, ...values }
        : { ...values },
      anchorId: 'top' as const,
    })))
  const stagedRowsRef = useRef<StagedRow[]>(stagedRows)
  const updateStagedRows = (fn: (rows: StagedRow[]) => StagedRow[]) => {
    stagedRowsRef.current = fn(stagedRowsRef.current)
    setStagedRows(stagedRowsRef.current)
    // The single choke point for staged-row mutation, so deferred-create hosts
    // get every add / edit / discard from one place. Read off the prop rather
    // than a ref: this is a plain function rebuilt each render, so it always
    // closes over the current callback.
    onStagedRowsChange?.(stagedRowsRef.current.map((r) => ({ ...r.values })))
  }
  // Staged-row commits currently in flight — dedupes the row-exit watcher
  // firing on top of an explicit Save click for the same row.
  const committingStagedRef = useRef<Set<string>>(new Set())
  // Just-saved records the active fetch doesn't return (server-side search /
  // filter doesn't match them). Rendered as an overlay after their anchor row
  // so a new record doesn't vanish the moment it's saved. Cleared whenever the
  // page/search/filter/sort/view changes.
  const [pinnedRecords, setPinnedRecords] = useState<Map<string, { record: TableRecord; afterId: string }>>(new Map())
  // Per-row error messages from the last batch save attempt. Keyed by
  // record id → error string. Used to highlight failing rows in red so the
  // user can see exactly which row needs attention. Cleared when the row is
  // edited again or the batch save succeeds.
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({})
  // Last save error — surfaced as a banner above the grid so validation
  // rule failures (and other 4xx/5xx from the records API) don't disappear
  // silently. Cleared on the next successful save / row select / edit.
  const [saveError, setSaveError] = useState<string | null>(null)
  // Which row is currently focused — used by `row` mode to detect when
  // the user has moved out and trigger the per-row commit.
  const [activeRowId, setActiveRowId] = useState<string | null>(null)

  // Page size — user-controlled, persists per-session via the picker below.
  const [pageSize, setPageSize] = useState(50)

  // Import / Export modal state
  const [showExport, setShowExport] = useState(false)
  const [showImport, setShowImport] = useState(false)
  const [importFile, setImportFile] = useState<File | null>(null)
  const [importError, setImportError] = useState<string | null>(null)
  const [importResult, setImportResult] = useState<{ created: number; updated: number } | null>(null)
  // Excel-import behavior: which columns act as "match keys" for upsert.
  // Empty = pure insert. Same semantics as TablePage.
  const [importUniqueFields, setImportUniqueFields] = useState<Set<string>>(new Set())

  // ── Data loading ──────────────────────────────────────────────────────────
  const { data: grid, isLoading: gridLoading } = useQuery({
    queryKey: ['data-grid', gridId],
    queryFn: () => dataGridsApi.get(gridId!),
    enabled: !!gridId,
  })

  const { data: table } = useQuery({
    queryKey: ['table', grid?.table_id],
    queryFn: () => tablesApi.get(orgId!, grid!.table_id),
    enabled: !!grid?.table_id,
  })

  // The logged-in user, for previewing `{{current_user}}` defaults and user
  // auto-fill on new rows. The store is filled by the app shell / portal; the
  // ['me'] query is the same fallback the forms use, so a host that never
  // filled the store can't leave a defaulted "Requested By" blank.
  const storeUser = useAuthStore((s) => s.user)
  const authToken = useAuthStore((s) => s.token)
  const { data: meUser } = useQuery({
    queryKey: ['me'],
    queryFn: () => import('@/api/auth').then((m) => m.authApi.me()),
    staleTime: 300_000,
    enabled: !!authToken && !storeUser,
  })
  const currentUser = storeUser ?? meUser ?? null
  const { data: fields = [] } = useQuery({
    queryKey: ['fields', grid?.table_id],
    queryFn: () => fieldsApi.list(orgId!, grid!.table_id),
    enabled: !!grid?.table_id,
    // Link columns (link_config on a text/uuid column) render exactly like
    // native user / lookup / relation columns — the link lives on the field,
    // so no per-grid override is needed.
    select: (fs) => fs.map(asRenderedField),
  })
  const fieldNamed = (column: string) => fields.find((f) => f.name === column)
  // A column fills other columns on pick when its field has a fill map, or
  // (legacy) this grid's override carries one.
  const hasLookupFill = (column: string, override: ColumnOverride) =>
    !!override.lookup_field_map?.length || fillEntriesOf(fieldNamed(column)).length > 0
  const hasRelationFill = (column: string, override: ColumnOverride) =>
    !!override.relation_field_map?.length || fillEntriesOf(fieldNamed(column)).length > 0

  const { data: savedViews = [] } = useQuery({
    queryKey: ['saved-views', grid?.table_id],
    queryFn: () => savedViewsApi.list(grid!.table_id),
    enabled: !!grid?.table_id,
  })

  // App relationships → resolve the table a relation/Table-Link column links to
  // even when the field's related_table_id is null (the FK lives in
  // table_relationships). Keyed by this table's column name.
  const { data: appRelationships = [] } = useQuery({
    queryKey: ['relationships', orgId, appId],
    queryFn: () => designerApi.listRelationships(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })
  const relatedTableByColumnName = useMemo(() => {
    const nameById = new Map(fields.map((f) => [f.id, f.name]))
    const m: Record<string, string> = {}
    for (const r of appRelationships) {
      if (r.from_field_id && r.to_table_id) {
        const n = nameById.get(r.from_field_id); if (n) m[n] = r.to_table_id
      }
      if (r.to_field_id && r.from_table_id) {
        const n = nameById.get(r.to_field_id); if (n) m[n] = r.from_table_id
      }
    }
    return m
  }, [appRelationships, fields])

  // The currently-open linked form's definition — needed to know which table
  // it belongs to. A linked form can be over a DIFFERENT table than the grid
  // (master-detail: grid = detail rows, form = the referenced entity); in that
  // case the form must render against its own table, and its mapped fields are
  // copied into the grid (detail) row on save (PITAI-306).
  const { data: linkedForm } = useQuery({
    queryKey: ['form', orgId, appId, formPopup?.formId],
    queryFn: () => formsApi.get(orgId!, appId!, formPopup!.formId),
    enabled: !!formPopup?.formId && !!orgId && !!appId,
  })

  // Resolve which view to apply: explicit activeViewId > grid.default_view_id > table is_default.
  const activeView: TableSavedView | null = useMemo(() => {
    if (!grid) return null
    if (activeViewId) return savedViews.find((v) => v.id === activeViewId) ?? null
    if (grid.default_view_id) return savedViews.find((v) => v.id === grid.default_view_id) ?? null
    return savedViews.find((v) => v.is_default) ?? null
  }, [grid, savedViews, activeViewId])

  // Hydrate filters / sort / column order from the active view ONCE per view change.
  const [hydratedViewId, setHydratedViewId] = useState<string | 'init' | null>(null)
  useEffect(() => {
    if (!grid || !fields.length) return
    const key = activeView?.id ?? 'init'
    if (hydratedViewId === key) return
    setHydratedViewId(key)
    const cfg = (activeView?.config ?? {}) as Partial<SavedViewConfig>
    // Filters come in three shapes across the app's history: the current
    // condition array, an older `[{field, value}]` list, and the oldest
    // `{col: text}` dict. Normalise all of them to conditions.
    if (Array.isArray(cfg.filters)) {
      const list = cfg.filters as unknown as Array<Record<string, unknown>>
      setColFilters(
        list
          .map((f): ColumnFilter | null => {
            if (typeof f.col === 'string' && typeof f.op === 'string') return f as unknown as ColumnFilter
            if (typeof f.field === 'string' && f.value) {
              return { col: f.field, op: 'contains', value: String(f.value) }
            }
            return null
          })
          .filter((f): f is ColumnFilter => f !== null),
      )
    } else if (cfg.filters && typeof cfg.filters === 'object') {
      setColFilters(
        Object.entries(cfg.filters as Record<string, string>)
          .filter(([, v]) => v && String(v).trim())
          .map(([col, v]) => ({ col, op: 'contains' as const, value: String(v) })),
      )
    } else {
      setColFilters([])
    }
    setSortCol(cfg.sort_col ?? null)
    setSortDir((cfg.sort_dir as 'asc' | 'desc') ?? 'asc')
    setHiddenCols(new Set(cfg.hidden_cols ?? []))
    // Column order: prefer saved view's col_order (field IDs → translate to names),
    // else build from grid.column_overrides.sort_order, else natural order.
    if (cfg.col_order && cfg.col_order.length > 0) {
      const namesById = new Map(fields.map((f) => [f.id, f.name]))
      setColOrder(cfg.col_order.map((id) => namesById.get(id) ?? '').filter(Boolean))
    } else {
      const overrides = grid.column_overrides ?? {}
      setColOrder([...fields]
        .sort((a, b) => {
          const ao = overrides[a.name]?.sort_order
          const bo = overrides[b.name]?.sort_order
          if (ao !== undefined && bo !== undefined) return ao - bo
          if (ao !== undefined) return -1
          if (bo !== undefined) return 1
          return 0
        })
        .map((f) => f.name)
      )
    }
    // Hydrate column widths: prefer saved view's col_widths, then fall back
    // to any width baked into the grid's column_overrides; missing entries
    // mean "auto" (no explicit width).
    setColWidths(cfg.col_widths ?? {})
    setColAggs(cfg.col_aggs ?? {})
  }, [grid, fields, activeView, hydratedViewId])

  // ── Derived: visible columns honoring grid overrides + view-hidden ───────
  const overrides = grid?.column_overrides ?? {}

  // Lookup→grid auto-fill on load (PITAI). For each lookup column that carries
  // a lookup_field_map, map every TARGET column back to its source lookup
  // column + lookup id, so a target cell with no stored value can resolve and
  // DISPLAY the value from the row's current lookup selection — no pick needed.
  const lookupAutoFillTargets = useMemo(() => {
    const sys = new Set(['id', 'created_at', 'updated_at', 'created_by', 'created_on', 'updated_by', 'updated_on'])
    const m = new Map<string, { lookupCol: string; source: string; lookupId: string }>()
    for (const [colName, ov] of Object.entries(overrides)) {
      if (ov?.field_type_override !== 'lookup' || !ov.lookup_id || !ov.lookup_field_map?.length) continue
      for (const { source, target, hidden } of ov.lookup_field_map) {
        if (!source || !target || hidden || target === colName || sys.has(target)) continue
        m.set(target, { lookupCol: colName, source, lookupId: ov.lookup_id })
      }
    }
    return m
  }, [overrides])

  // Effective width for a column: live drag-state wins over any grid-level
  // override which wins over "auto". Returns undefined when nothing is set
  // so the table layout falls back to natural sizing.
  const widthFor = (fieldName: string): number | undefined => {
    if (colWidths[fieldName]) return colWidths[fieldName]
    return overrides[fieldName]?.width
  }

  // All columns in display order (used by the Columns picker so the user can
  // toggle visibility for any field, including ones currently hidden).
  const orderedFields = useMemo(() => {
    if (!grid) return [] as FieldLite[]
    const byName = new Map(fields.map((f) => [f.name, f as FieldLite]))
    const out: FieldLite[] = []
    for (const name of colOrder) {
      const f = byName.get(name)
      if (f) out.push(f)
    }
    for (const f of fields as FieldLite[]) {
      if (!colOrder.includes(f.name)) out.push(f)
    }
    return out
  }, [grid, fields, colOrder])

  const visibleColumns = useMemo(() => {
    return orderedFields
      // Grid-level override `hidden:true` is hard-hidden (config decision).
      // Per-session hiddenCols is soft-hidden (user toggled it off in this view).
      .filter((f) => !(overrides[f.name]?.hidden) && !hiddenCols.has(f.name))
      // In a child grid every row links to the same parent — the parent
      // column is noise, and editing it would move the row out of this list.
      .filter((f) => !parentFkColumn || f.name !== parentFkColumn)
      .map((f) => ({ field: f, override: overrides[f.name] ?? {} }))
  }, [orderedFields, overrides, hiddenCols, parentFkColumn])

  // Role field-security per column name (server-computed for the caller's
  // role). Hidden → value masked + cell locked; read-only → cell locked.
  const fieldSecByName = useMemo(() => {
    const m = new Map<string, { hidden: boolean; readonly: boolean }>()
    for (const f of fields) m.set(f.name, { hidden: !!f.restricted_hidden, readonly: !!f.restricted_readonly })
    return m
  }, [fields])

  // Columns that can hold an inline editor — the set Tab navigates across.
  // Mirrors the per-cell `isEditable` check (grid editable + not read-only),
  // and excludes formula (computed, no editor) and system/audit columns.
  const editableColumns = useMemo(() => {
    if (!(grid?.is_editable ?? true)) return []
    return visibleColumns.filter(({ field, override }) => {
      if (override.read_only) return false
      const ft = (override.field_type_override as string) || field.field_type
      if (ft === 'formula') return false
      if (SYSTEM_AUDIT_COLUMNS.has(field.name)) return false
      return true
    })
  }, [visibleColumns, grid])

  // Shared per-cell editability check (hoisted out of renderCell so the
  // <td>-level dblclick/keyboard handlers gate on the same rules): the grid
  // must be editable, the column not read-only at the grid or role level, not
  // role-hidden, not computed, and not a system/audit column.
  const isCellEditable = (fieldName: string, override: ColumnOverride, effectiveType: string): boolean => {
    if (!(grid?.is_editable ?? true)) return false
    if (table?.share_subscription_id) return false  // read-only copy of another org's shared table
    if (override.read_only) return false
    // The FIELD's own Read only (table schema) and auto-numbers lock the cell
    // in every grid — the server drops such writes anyway, so letting the
    // editor open (e.g. a lookup picker) only made the edit silently revert.
    const field = fieldNamed(fieldName)
    if (field?.is_readonly || field?.field_type === 'sequence' || effectiveType === 'sequence') return false
    if (parentFkColumn && fieldName === parentFkColumn) return false  // locked to the parent
    if (SYSTEM_AUDIT_COLUMNS.has(fieldName)) return false
    if (effectiveType === 'formula') return false
    const sec = fieldSecByName.get(fieldName)
    return !sec?.hidden && !sec?.readonly
  }

  // How a cell edits — mirrors renderCell's branch order so the <td> handlers
  // know whether Enter/typing should open an inline editor, pop a picker,
  // toggle a checkbox, or stay hands-off (cells driven by their own widget
  // buttons: linked form / file / svg).
  const editorKindFor = (field: FieldLite, override: ColumnOverride): 'inline' | 'picker' | 'toggle' | 'widget' | 'none' => {
    const ft = (override.field_type_override as string) || field.field_type
    if (ft === 'formula') return 'none'
    if (override.linked_form_id && ft !== 'multi_select') return 'widget'
    if (ft === 'svg' || ft === 'file') return 'widget'
    if (ft === 'boolean') return 'toggle'
    if (ft === 'multi_select') return override.lookup_id ? 'picker' : 'inline'
    if (override.lookup_id ?? (ft === 'lookup' ? field.formula : null)) return 'picker'
    const relTableId = field.related_table_id ?? override.relation_table_id ?? relatedTableByColumnName[field.name]
    if (relTableId && orgId && (ft === 'relation' || !override.field_type_override)) return 'picker'
    if ((ft === 'user' || USER_ID_SYSTEM_COLUMNS.includes(field.name)) && orgId) {
      return USER_ID_SYSTEM_COLUMNS.includes(field.name) ? 'none' : 'picker'
    }
    return 'inline'
  }

  const cfg = (activeView?.config ?? {}) as Partial<SavedViewConfig>

  // ── Filters to send the server ───────────────────────────────────────────
  // Parent-scope (form attachment) pins the grid to one parent record and so
  // keeps using the single `filter_col`/`filter_val` pair. The user's own
  // column conditions go through `filters`, which ANDs any number of them —
  // they now coexist with parent scope instead of being dropped.
  const parentScopeActive = !!parentRecordId && !!parentFkColumn
  const queryFilterCol = parentScopeActive ? parentFkColumn! : undefined
  const queryFilterVal = parentScopeActive ? parentRecordId! : undefined
  // External conditions win over a user condition on the same column, so the
  // injected scope can never be widened from the filter row.
  const activeFilters = externalFilters.length
    ? [...externalFilters, ...colFilters.filter((f) => !externalFilters.some((e) => e.col === f.col))]
    : colFilters
  // Column conditions are precise; a global LIKE across every text column on
  // top of them is just noise, so search stands down while they're active.
  const querySearch = activeFilters.length === 0 && globalSearch.trim() ? globalSearch.trim() : undefined
  const debouncedSearch = useDebounced(querySearch, 350)
  const filtersKey = JSON.stringify(activeFilters)

  /** Set (or clear, with `null`) the single condition for one column. */
  const setColFilter = (col: string, next: ColumnFilter | null) => {
    setColFilters((prev) => {
      const rest = prev.filter((f) => f.col !== col)
      return next ? [...rest, next] : rest
    })
  }

  // Resolve lookup options so we can compute label-matching values for the search term.
  const gridLookupIds = useMemo(() => {
    const ids = new Set<string>()
    for (const ov of Object.values(overrides)) {
      if (ov?.field_type_override === 'lookup' && ov.lookup_id) ids.add(ov.lookup_id)
    }
    // Also include native lookup-typed fields whose lookup id lives in field.formula.
    for (const { field } of visibleColumns) {
      if (field.field_type === 'lookup' && field.formula) ids.add(field.formula)
    }
    return Array.from(ids)
  }, [overrides, visibleColumns])

  const gridLookupResults = useQueries({
    queries: gridLookupIds.map((id) => ({
      queryKey: ['lookup-options', id],
      queryFn: () => lookupsApi.resolve(id),
      staleTime: 60_000,
    })),
  })

  const gridResolvedLookups = useMemo(() => {
    const m: Record<string, LookupOption[]> = {}
    gridLookupIds.forEach((id, i) => { m[id] = (gridLookupResults[i].data as LookupOption[]) ?? [] })
    return m
  }, [gridLookupIds, gridLookupResults])

  const gridLookupMatches = useMemo(
    () => computeLookupMatches(overrides, gridResolvedLookups, debouncedSearch ?? ''),
    [debouncedSearch, gridResolvedLookups],  // eslint-disable-line react-hooks/exhaustive-deps
  )

  const { data: recordsPage, isFetching: recordsFetching, refetch: refetchRecords } = useQuery({
    queryKey: ['data-grid-records', gridId, page, pageSize, queryFilterCol, queryFilterVal, debouncedSearch, sortCol, sortDir, gridLookupMatches, filtersKey],
    queryFn: async () => {
      // OFFLINE: resolve the page from the prewarmed corpus (client-side
      // filter/sort/paginate). Lookup-match filtering is server-side only, so
      // offline falls back to the plain corpus filters. Online: hit the server.
      if (!isOnline && grid?.table_id) {
        const corpus = qc.getQueryData<Record<string, unknown>[]>(corpusQueryKey(grid.table_id))
          ?? await tablesApi.listAllRecords(orgId!, grid.table_id, CORPUS_LIMIT)
        // The offline resolver understands only one LIKE column, so a
        // multi-condition filter degrades to its first `contains` condition
        // rather than silently returning unfiltered rows.
        const offlineText = activeFilters.find((f) => f.op === 'contains' && f.value)
        return resolveRecords(corpus, {
          page, page_size: pageSize,
          filter_col: queryFilterCol ?? offlineText?.col,
          filter_val: queryFilterVal ?? offlineText?.value,
          search: debouncedSearch, sort_col: sortCol ?? undefined, sort_dir: sortDir,
        })
      }
      return tablesApi.listRecords(orgId!, grid!.table_id, {
        page,
        page_size: pageSize,
        filter_col: queryFilterCol,
        filter_val: queryFilterVal,
        search: debouncedSearch,
        sort_col: sortCol ?? undefined,
        sort_dir: sortDir,
        lookupMatches: gridLookupMatches.length ? gridLookupMatches : undefined,
        filters: activeFilters.length ? activeFilters : undefined,
      })
    },
    // Deferred create has no parent to scope by, so an unfiltered fetch would
    // show every row in the child table as if it belonged to this record.
    enabled: !!grid?.table_id && !deferCreate,
  })

  const extractApiError = (e: { response?: { data?: { detail?: unknown; error?: { message?: string } } }; message?: string }): string => {
    const data = e?.response?.data
    // Pike backend returns { error: { message } } for all PikeException types
    // (ValidationError, ConflictError, etc.). Check that shape first.
    if (typeof data?.error?.message === 'string') return data.error.message
    // FastAPI Pydantic validation surfaces detail as a string or list.
    const detail = data?.detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) return detail.map((d) => (typeof d === 'string' ? d : JSON.stringify(d))).join('; ')
    return e?.message ?? 'Save failed.'
  }

  // Replace a pinned overlay copy with a fresh record (post-PATCH response),
  // so edits to a pinned row don't visually revert to the pre-edit snapshot.
  const refreshPinnedRecord = (record: TableRecord) => {
    setPinnedRecords((prev) => {
      const id = String(record.id)
      const entry = prev.get(id)
      if (!entry) return prev
      const next = new Map(prev)
      next.set(id, { ...entry, record })
      return next
    })
  }

  const updateCellMutation = useMutation({
    mutationFn: ({ recordId, data }: { recordId: string; data: Record<string, unknown> }) =>
      offlineUpdateRecord(qc, orgId!, grid!.table_id, recordId, data),
    onSuccess: ({ record, queued }) => {
      qc.invalidateQueries({ queryKey: ['data-grid-records', gridId] })
      refreshPinnedRecord(record)
      setEditingCell(null)
      setCellDraft('')
      setSaveError(null)
      if (queued) toast({ title: 'Saved offline', description: 'Will sync when you reconnect.' })
    },
    onError: (e: { response?: { data?: { detail?: unknown } }; message?: string }) => {
      setSaveError(extractApiError(e))
    },
  })

  // Bulk delete — fires N delete calls in parallel. Simple and fast for
  // the typical interactive use (a few dozen rows); for larger batches the
  // user should script via a tool. Routed through the offline-aware helper:
  // this bar is the ONLY delete path now (the per-row trash button is gone),
  // so it must keep queueing to the portal outbox when offline.
  const bulkDeleteMutation = useMutation({
    mutationFn: async (ids: string[]) =>
      Promise.all(ids.map((id) => offlineDeleteRecord(qc, orgId!, grid!.table_id, id))),
    onSuccess: (results) => {
      qc.invalidateQueries({ queryKey: ['data-grid-records', gridId] })
      setSelectedIds(new Set())
      setSaveError(null)
      if (results.some((r) => r.queued)) toast({ title: 'Saved offline', description: 'Will sync when you reconnect.' })
    },
    onError: (e: { response?: { data?: { detail?: unknown } }; message?: string }) => {
      setSaveError(extractApiError(e))
    },
  })

  // Clear selection whenever the page or filter changes so stale ids
  // can't get deleted from a row the user no longer sees. The selected /
  // editing cell is dropped for the same reason — its record may no longer
  // be on the page. Pinned overlays are scoped to the result set they were
  // saved into, so they clear too. Staged rows deliberately survive (they
  // live outside the fetch entirely; the unsaved-changes guard is what asks
  // before a control that would get here fires).
  useEffect(() => {
    setSelectedIds(new Set())
    setSelectedCell(null)
    setEditingCell(null)
    setPinnedRecords(new Map())
  }, [page, pageSize, queryFilterCol, queryFilterVal, debouncedSearch, sortCol, sortDir, activeViewId, filtersKey])

  // Save current state as a new SavedView (or update existing default)
  const createViewMutation = useMutation({
    mutationFn: (params: { name: string; is_default: boolean }) =>
      savedViewsApi.create(grid!.table_id, {
        name: params.name,
        is_default: params.is_default,
        config: {
          view_type: 'grid',
          filters: colFilters,
          sort_col: sortCol,
          sort_dir: sortDir,
          hidden_cols: Array.from(hiddenCols),
          col_order: orderedFields.map((f) => f.id),
          col_widths: colWidths,
          col_aggs: colAggs,
        } as SavedViewConfig,
      }),
    onSuccess: (sv) => {
      qc.invalidateQueries({ queryKey: ['saved-views', grid?.table_id] })
      setShowSaveView(false)
      setSaveViewName('')
      setSaveViewAsDefault(false)
      setActiveViewId(sv.id)
    },
  })

  const setDefaultViewMutation = useMutation({
    mutationFn: ({ viewId, isDefault }: { viewId: string; isDefault: boolean }) =>
      savedViewsApi.update(grid!.table_id, viewId, { is_default: isDefault }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['saved-views', grid?.table_id] }),
  })

  const renameGridMutation = useMutation({
    mutationFn: (name: string) => dataGridsApi.update(gridId!, { name }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['data-grid', gridId] })
      qc.invalidateQueries({ queryKey: ['data-grids', appId] })
      setEditingName(false)
    },
  })

  // ── Export ────────────────────────────────────────────────────────────────
  // Both formats start from the same data: every record fetched up to a
  // safe cap. CSV respects the grid's visible-columns + display-label
  // overrides; Excel uses the backend's standard export and ignores grid
  // overrides (kept consistent with TablePage's Export Excel behavior).
  const triggerDownload = (blob: Blob, filename: string) => {
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.click()
    URL.revokeObjectURL(url)
  }

  const exportExcelMutation = useMutation({
    // Export only the grid's visible, non-role-hidden columns in display order.
    mutationFn: () => tablesApi.exportExcel(
      orgId!, grid!.table_id,
      visibleColumns.filter((c) => !fieldSecByName.get(c.field.name)?.hidden).map((c) => c.field.name),
    ),
    onSuccess: (blob) => {
      triggerDownload(blob, `${grid?.name ?? 'data-grid'}.xlsx`)
      setShowExport(false)
    },
  })

  const exportCsvMutation = useMutation({
    mutationFn: async () => {
      // Build CSV client-side from visible, non-role-hidden columns so grid
      // overrides (display label + visibility + order) show up in the file.
      const all = await tablesApi.listAllRecords(orgId!, grid!.table_id)
      const exportCols = visibleColumns.filter((c) => !fieldSecByName.get(c.field.name)?.hidden)
      const headers = exportCols.map((c) => resolveColumnLabel(c.field, c.override))
      const cols = exportCols.map((c) => c.field.name)
      const escape = (v: unknown): string => {
        if (v === null || v === undefined) return ''
        const s = typeof v === 'object' ? JSON.stringify(v) : String(v)
        // Quote any cell that contains a delimiter, quote, or newline.
        if (/[",\n\r]/.test(s)) return `"${s.replace(/"/g, '""')}"`
        return s
      }
      const lines = [headers.map(escape).join(',')]
      for (const r of all) {
        lines.push(cols.map((c) => escape(r[c])).join(','))
      }
      // Prepend UTF-8 BOM so Excel opens non-ASCII correctly on Windows.
      return new Blob(['﻿' + lines.join('\n')], { type: 'text/csv;charset=utf-8' })
    },
    onSuccess: (blob) => {
      triggerDownload(blob, `${grid?.name ?? 'data-grid'}.csv`)
      setShowExport(false)
    },
  })

  // ── Import ────────────────────────────────────────────────────────────────
  // Auto-routes to Excel or CSV endpoint based on the file extension. The
  // upsert match-key list is shared across both formats.
  const importMutation = useMutation({
    mutationFn: () => {
      const f = importFile!
      const uniques = Array.from(importUniqueFields)
      return f.name.toLowerCase().endsWith('.csv')
        ? tablesApi.importCsv(orgId!, grid!.table_id, f, uniques)
        : tablesApi.importExcel(orgId!, grid!.table_id, f, uniques)
    },
    onSuccess: (res) => {
      qc.invalidateQueries({ queryKey: ['data-grid-records', gridId] })
      setImportResult(res)
      setImportFile(null)
      setImportError(null)
    },
    onError: (e: { response?: { data?: { detail?: string } }; message?: string }) => {
      setImportError(e?.response?.data?.detail ?? e?.message ?? 'Import failed. Verify the file matches the table\'s columns.')
    },
  })

  const handleImportFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const f = e.target.files?.[0]
    if (!f) return
    const lower = f.name.toLowerCase()
    if (!lower.endsWith('.xlsx') && !lower.endsWith('.xls') && !lower.endsWith('.csv')) {
      setImportError('Please select a .xlsx, .xls, or .csv file.')
      return
    }
    setImportFile(f)
    setImportError(null)
    setImportResult(null)
  }

  const importableFields = useMemo(
    () => fields.filter((f) => !overrides[f.name]?.hidden),
    [fields, overrides],
  )

  // Keep a stable ref to recordsPage so the draft-init effect can read the
  // current server value without re-running every time a mutation refetches.
  const recordsPageRef = useRef(recordsPage)
  recordsPageRef.current = recordsPage

  // Resolve any display-row id — staged temp id, fetched record id, or pinned
  // overlay id — to its current row values. Staged rows come back as a
  // synthetic record ({ id: tempId, ...values }) so every caller (draft init,
  // commit, keyboard copy) reads them uniformly. Staged/fetched rows read
  // through refs (synchronous writes win races; no dependency churn in the
  // draft-init effect); pinned reads the current render's map, which is
  // always fresh by the time an editor opens on a pinned row.
  const findDisplayRecord = (id: string): Record<string, unknown> | undefined => {
    if (isStagedId(id)) {
      const s = stagedRowsRef.current.find((x) => x.tempId === id)
      return s ? { id: s.tempId, ...s.values } : undefined
    }
    const rec = recordsPageRef.current?.items.find((r) => String(r.id) === id)
    return rec ?? pinnedRecords.get(id)?.record
  }

  /** The value a cell is actually showing: the unsaved pending edit when there
   *  is one, else the stored value. Every clipboard / fill / undo path reads
   *  through here so they all agree with what's on screen. */
  const cellValueFor = (recordId: string, column: string): unknown => {
    const row = pending[recordId]
    if (row && column in row) return row[column]
    return findDisplayRecord(recordId)?.[column]
  }

  // Effective render type for a column — the grid override wins over the
  // field's native type. Used to pick the right editor + normalisation.
  const effectiveTypeFor = (column: string): string => {
    const col = visibleColumns.find((c) => c.field.name === column)
    return col ? ((col.override.field_type_override as string) || col.field.field_type) : ''
  }

  /** Display label for a column, for filter chips and placeholders. */
  const labelForColumn = (column: string): string => {
    const col = visibleColumns.find((c) => c.field.name === column)
    return col ? resolveColumnLabel(col.field, col.override) : column
  }

  /** Distinct values on the loaded page — the only option source a `select`
   *  column without a bound lookup has (it's plain VARCHAR). Good enough to
   *  filter by: what you can see is what you can pick. */
  const distinctValuesFor = (column: string): string[] => {
    const seen = new Set<string>()
    for (const r of recordsPage?.items ?? []) {
      const raw = r[column]
      if (raw == null || raw === '') continue
      for (const part of String(raw).split(',')) {
        const v = part.trim()
        if (v) seen.add(v)
      }
    }
    return Array.from(seen).sort()
  }

  /** Plain-text columns whose values are a small repeating vocabulary, which
   *  read far better as chips than as a column of identical grey words.
   *
   *  Decided per column over the loaded page rather than per cell, so a column
   *  can't render as chips on one row and text on the next. Columns that
   *  already have a richer renderer (lookup, select, relation, date…) never
   *  reach here, and an explicit `display_style` overrides the inference. */
  const autoChipColumns = useMemo(() => {
    const rows = recordsPage?.items ?? []
    const chip = new Set<string>()
    if (rows.length === 0) return chip
    for (const { field, override } of visibleColumns) {
      if (override.display_style && override.display_style !== 'auto') continue
      const type = (override.field_type_override as string) || field.field_type
      // Prose columns are excluded by type — a Notes column can pass a
      // cardinality test on a small page and still never want chips.
      if (!['text', 'string', 'varchar'].includes(type)) continue
      const values = rows.map((r) => (r[field.name] == null ? '' : String(r[field.name]).trim()))
      if (looksLowCardinality(values, rows.length)) chip.add(field.name)
    }
    return chip
  }, [recordsPage, visibleColumns])

  // Only initialise cellDraft when the *active cell* changes (new cell opened).
  // Excluding recordsPage from deps prevents a post-mutation refetch from
  // clobbering a draft the user has already started typing in the new cell.
  // The draft seeds from the PENDING buffer before the server value — in
  // row/batch modes re-entering an edited cell must show the staged value,
  // not resurrect the stale server one. Reading `pending` from the closure is
  // safe: staging always lands in the same render pass as (or earlier than)
  // the editingCell change that triggers this effect.
  useEffect(() => {
    if (!editingCell) return
    // Opened by typing a character: beginEdit already seeded the draft with
    // that character (replace-on-type, the spreadsheet convention).
    if (editingCell.seed !== undefined) return
    // Inline row lookup (same shape as findDisplayRecord, which the linter
    // won't accept inside an effect): staged values first, then the fetched
    // page, then any pinned overlay copy.
    const stagedRow = isStagedId(editingCell.recordId)
      ? stagedRowsRef.current.find((x) => x.tempId === editingCell.recordId)
      : undefined
    const rec = stagedRow
      ? stagedRow.values
      : recordsPageRef.current?.items.find((r) => String(r.id) === editingCell.recordId)
        ?? pinnedRecords.get(editingCell.recordId)?.record
    const pendingRow = pending[editingCell.recordId]
    const raw = pendingRow && editingCell.column in pendingRow
      ? pendingRow[editingCell.column]
      : rec?.[editingCell.column]
    const ft = effectiveTypeFor(editingCell.column)
    if (ft === 'date') setCellDraft(editTextForDate(raw))
    else if (ft === 'datetime' || ft === 'timestamptz') setCellDraft(editTextForDateTime(raw))
    else setCellDraft(raw == null ? '' : String(raw))
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editingCell])

  // Memoized so downstream useMemos (displayRows) don't recompute on every
  // render from a fresh `?? []` array identity.
  const records = useMemo(() => recordsPage?.items ?? [], [recordsPage])
  // Deferred create has no server-side rows, so the only meaningful count is
  // how many the user has staged.
  const total = deferCreate ? stagedRows.length : recordsPage?.total ?? 0

  // Let a host render a row-count badge without duplicating the query.
  useEffect(() => { onRecordCountChange?.(total) }, [total, onRecordCountChange])

  // A shared copy (another org's table) takes no writes, whatever the grid says.
  const isEditable = (grid?.is_editable ?? true) && !table?.share_subscription_id
  const { can } = useAppPermissions(appId, grid?.table_id)
  // Delete affordance (the Delete button on the selection bar) requires both
  // an editable grid AND record-delete permission — mirrors how Add record
  // gates on can('record', 'create').
  const canDelete = isEditable && can('record', 'delete')
  // Create affordances (Add record button, staged rows, Duplicate).
  const canCreate = isEditable && can('record', 'create')
  // The selection checkboxes feed the selection bar's two actions — Duplicate
  // (record-create) and Delete (record-delete) — so the column renders when
  // either action is usable, and stays hidden when neither is.
  const showSelectCol = canDelete || canCreate
  // Trailing gutter holding the per-row hover actions (Duplicate / Delete).
  // Acting on ONE row previously meant ticking its checkbox to summon the
  // selection bar — three interactions for a one-row operation.
  const showRowActions = canCreate || canDelete
  const gutter = gutterClasses(showOpenCol)

  // ── Frozen leading column ────────────────────────────────────────────────
  // A wide grid scrolls horizontally and the row loses all identity once its
  // leading column leaves the viewport. The gutters and the first data column
  // are pinned so "which row am I on" survives the scroll.
  //
  // Opt-in, per grid: this used to be unconditional, but it only earns its
  // keep once the grid is wide enough to scroll, and it costs an opaque
  // background on every pinned cell (see below). `freeze_first_column` is
  // false on a grid nobody has configured, which means no pinning at all.
  //
  // Offsets are MEASURED, not assumed. They used to be a hard-coded 40px per
  // gutter, on the stated grounds that "both gutters are a fixed `w-10`" —
  // which was never true. `w-10` is only on the two cells of the FIRST header
  // row; the filter row and every body cell set no width at all, and this
  // <table> is auto-layout (no `table-fixed`), where a width class is a hint
  // the browser may exceed to fit content. The lead gutter's `pl-3` did exactly
  // that. So the first data column was pinned 80px from the left while the
  // gutters ahead of it occupied more, and the shortfall showed up as a
  // vertical band between the checkbox and the first column through which the
  // scrolling columns were plainly visible.
  //
  // Frozen cells carry their own opaque `bg-card` (a transparent sticky cell
  // would have the scrolling columns slide visibly underneath it), so the
  // faint `/5` row tints don't extend into them — the row-state *rings* are
  // drawn on the <tr> and do still outline the frozen cells, so no state
  // signal is actually lost.
  const freezeFirstCol = grid?.freeze_first_column ?? false
  const openColRef = useRef<HTMLTableCellElement | null>(null)
  const selectColRef = useRef<HTMLTableCellElement | null>(null)
  const [gutterW, setGutterW] = useState({ open: 0, select: 0 })
  useLayoutEffect(() => {
    // Sub-pixel widths are kept rather than rounded: the two gutters are summed
    // to place the first column, so rounding each one leaves a hairline seam at
    // the divider — the same bug this replaces, one pixel wide.
    const measure = () => setGutterW((prev) => {
      const open = openColRef.current?.getBoundingClientRect().width ?? 0
      const select = selectColRef.current?.getBoundingClientRect().width ?? 0
      // Bail out when nothing moved: this runs from a ResizeObserver, and an
      // unconditional setState there is an infinite layout loop.
      return prev.open === open && prev.select === select ? prev : { open, select }
    })
    measure()
    const ro = new ResizeObserver(measure)
    if (openColRef.current) ro.observe(openColRef.current)
    if (selectColRef.current) ro.observe(selectColRef.current)
    return () => ro.disconnect()
  }, [showOpenCol, showSelectCol])
  const selectColLeft = showOpenCol ? gutterW.open : 0
  const firstColLeft = (showOpenCol ? gutterW.open : 0) + (showSelectCol ? gutterW.select : 0)
  /** Frozen-cell styling for a <td>/<th>. `divider` marks the last frozen
   *  cell, which carries the edge shadow separating pinned from scrolling.
   *  Header cells pass `bg-surface` to match the rest of the <thead> band,
   *  and sit above body cells (their <thead> is already sticky at z-10).
   *
   *  `null` when the grid doesn't freeze its first column — callers treat
   *  that as "this cell is ordinary", which also drops the opaque background
   *  so the row tints reach the leading cells again. */
  const frozenCell = (left: number, opts: { divider?: boolean; header?: boolean } = {}) => (
    freezeFirstCol
      ? {
        className: cn(
          'sticky',
          opts.header ? 'bg-surface' : 'bg-card',
          opts.divider && 'border-r border-border shadow-[2px_0_4px_-2px_rgba(0,0,0,0.15)]',
        ),
        style: { left, zIndex: opts.header ? 3 : 2 } as React.CSSProperties,
      }
      : null
  )

  // The rows the <tbody> actually renders: top-anchored staged rows first,
  // then each fetched record followed by any pinned/staged rows anchored to
  // it. Pinned overlays are skipped when the fetch already contains their id
  // (no double render); staged/pinned rows whose anchor left the page fall
  // back to the end of the list so an unsaved row is never silently hidden.
  const displayRows = useMemo<DisplayRow[]>(() => {
    const fetchedIds = new Set(records.map((r) => String(r.id)))
    const pinnedByAfter = new Map<string, TableRecord[]>()
    for (const [id, entry] of pinnedRecords) {
      if (fetchedIds.has(id)) continue
      const list = pinnedByAfter.get(entry.afterId) ?? []
      list.push(entry.record)
      pinnedByAfter.set(entry.afterId, list)
    }
    const stagedByAnchor = new Map<string, StagedRow[]>()
    for (const s of stagedRows) {
      const list = stagedByAnchor.get(s.anchorId) ?? []
      list.push(s)
      stagedByAnchor.set(s.anchorId, list)
    }
    const out: DisplayRow[] = []
    const usedPinned = new Set<string>()
    const usedStaged = new Set<string>()
    const emit = (anchor: string) => {
      for (const rec of pinnedByAfter.get(anchor) ?? []) {
        const pid = String(rec.id)
        if (usedPinned.has(pid)) continue
        usedPinned.add(pid)
        out.push({ kind: 'pinned', record: rec })
        // Rows anchored to this pinned row (its duplicate, a row saved after
        // it) render right under it. usedPinned guards against cycles.
        emit(pid)
      }
      for (const s of stagedByAnchor.get(anchor) ?? []) {
        if (usedStaged.has(s.tempId)) continue
        usedStaged.add(s.tempId)
        out.push({ kind: 'staged', staged: s })
      }
    }
    emit('top')
    for (const r of records) {
      out.push({ kind: 'record', record: r })
      emit(String(r.id))
    }
    // Orphan fallback: anchors that left the page.
    for (const [id, entry] of pinnedRecords) {
      if (fetchedIds.has(id) || usedPinned.has(id)) continue
      out.push({ kind: 'pinned', record: entry.record })
    }
    for (const s of stagedRows) {
      if (!usedStaged.has(s.tempId)) out.push({ kind: 'staged', staged: s })
    }
    return out
  }, [records, stagedRows, pinnedRecords])
  // Row ids in display order — what Tab / arrow navigation traverses, so
  // staged and pinned rows are reachable in position.
  const displayRowIds = useMemo(
    () => displayRows.map((dr) => (dr.kind === 'staged' ? dr.staged.tempId : String(dr.record.id))),
    [displayRows],
  )

  // ── Range selection ───────────────────────────────────────────────────────
  // The selected rectangle, as index bounds into `displayRowIds` ×
  // `visibleColumns`. Null when either end has left the page (a refetch
  // dropped the anchor row) — safer than clamping, which would silently
  // copy or paste over rows the user never selected.
  const selectionRange = useMemo(() => {
    if (!selectedCell) return null
    const anchor = selectionAnchor ?? selectedCell
    const colIdx = (name: string) => visibleColumns.findIndex((c) => c.field.name === name)
    const r1 = displayRowIds.indexOf(anchor.recordId)
    const r2 = displayRowIds.indexOf(selectedCell.recordId)
    const c1 = colIdx(anchor.column)
    const c2 = colIdx(selectedCell.column)
    if (r1 < 0 || r2 < 0 || c1 < 0 || c2 < 0) return null
    return {
      top: Math.min(r1, r2), bottom: Math.max(r1, r2),
      left: Math.min(c1, c2), right: Math.max(c1, c2),
    }
  }, [selectedCell, selectionAnchor, displayRowIds, visibleColumns])

  const isMultiCellSelection = !!selectionRange
    && (selectionRange.top !== selectionRange.bottom || selectionRange.left !== selectionRange.right)

  /** Row ids / column names covered by the current selection, in display order. */
  const rangeRowIds = () => (selectionRange
    ? displayRowIds.slice(selectionRange.top, selectionRange.bottom + 1) : [])
  const rangeColumns = () => (selectionRange
    ? visibleColumns.slice(selectionRange.left, selectionRange.right + 1) : [])

  // Membership test for the renderer. Keyed by index pair rather than by
  // `recordId`/column name — those are user-controlled strings that would
  // need escaping to concatenate safely, and the body map has both indices
  // to hand anyway. Always false for a single-cell selection: the focus ring
  // already says everything there is to say about one cell.
  const inSelectedRange = (rowIdx: number, colIdx: number) =>
    !!selectionRange && isMultiCellSelection
    && rowIdx >= selectionRange.top && rowIdx <= selectionRange.bottom
    && colIdx >= selectionRange.left && colIdx <= selectionRange.right

  // ── Cross-table linked form: find the matching record (PITAI-306) ───────────
  // When a linked-form column belongs to another table and the clicked row
  // already holds mapped data, look up that record:
  //   SELECT … FROM {form_table} WHERE {form_col} = {grid value} LIMIT 1
  // so the popup can show its current values and edits UPDATE it. The pairing
  // comes entirely from the user-configured form_field_map: pick the mapping
  // whose grid column actually has a value on this row (preferring the clicked
  // column when it's itself a mapped target), and match the form's `source`
  // column against that value. This works no matter which column the form is
  // attached to.
  const formCrossTable = !!linkedForm && !!grid && linkedForm.table_id !== grid.table_id
  const formMatchKey = useMemo(() => {
    if (!formCrossTable || !formPopup?.column) return null
    const map = overrides[formPopup.column]?.form_field_map
    const row = (records.find((r) => r.id === formPopup.recordId)
      ?? pinnedRecords.get(String(formPopup.recordId ?? ''))?.record) as Record<string, unknown> | undefined
    if (!map?.length || !row) return null
    const hasValue = (mm: { source: string; target: string }) =>
      !!mm.source && row[mm.target] != null && String(row[mm.target]).trim() !== ''
    // Prefer a mapping that points at the clicked column; else the first
    // mapping whose grid value is populated.
    const m = map.find((mm) => mm.target === formPopup.column && hasValue(mm)) ?? map.find(hasValue)
    if (!m) return null
    return { col: m.source, value: String(row[m.target]) }
  }, [formCrossTable, formPopup, overrides, records, pinnedRecords])
  const { data: formMatchList } = useQuery({
    queryKey: ['form-match', linkedForm?.table_id, formMatchKey?.col, formMatchKey?.value],
    queryFn: () => tablesApi.listRecords(orgId!, linkedForm!.table_id, {
      filter_col: formMatchKey!.col, filter_val: formMatchKey!.value, page_size: 5,
    }),
    enabled: !!(formCrossTable && linkedForm?.table_id && formMatchKey && orgId),
  })
  const formMatchedRecord: Record<string, unknown> | null = formMatchKey
    ? (formMatchList?.items?.find((r) => String((r as Record<string, unknown>)[formMatchKey.col]) === formMatchKey.value) as Record<string, unknown> | undefined ?? null)
    : null

  // ── Unsaved-changes guard ─────────────────────────────────────────────────
  // Pagination / search / sort / filter / view changes hide (and, for staged
  // rows, would silently drop) the unsaved buffers. Every in-grid control that
  // changes the result set calls this first: OK discards everything and lets
  // the action proceed, Cancel aborts it. Once discarded, subsequent calls
  // pass straight through (no prompt storm on typed search characters).
  // Deliberately in-grid + beforeunload only — in-app route navigation is
  // intentionally unguarded (BrowserRouter, no blocker; user decision).
  const confirmGuard = (): boolean => {
    if (Object.keys(pending).length === 0 && stagedRowsRef.current.length === 0) return true
    if (!window.confirm('You have unsaved changes in this grid. Discard them and continue?')) return false
    setPending({})
    setRowErrors({})
    updateStagedRows(() => [])
    setSaveError(null)
    return true
  }

  // Guarded page change — all four pagination buttons route through here.
  const changePage = (next: number) => {
    if (next === page) return
    if (!confirmGuard()) return
    setPage(next)
  }

  // ── Sort toggle ───────────────────────────────────────────────────────────
  const toggleSort = (col: string) => {
    if (!confirmGuard()) return
    if (sortCol !== col) {
      setSortCol(col)
      setSortDir('asc')
    } else if (sortDir === 'asc') {
      setSortDir('desc')
    } else {
      setSortCol(null)
      setSortDir('asc')
    }
  }

  // ── Column DnD reorder ────────────────────────────────────────────────────
  const headerSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }))
  const handleDragEnd = (e: DragEndEvent) => {
    const { active, over } = e
    if (!over || active.id === over.id) return
    const oldIdx = visibleColumns.findIndex((c) => c.field.name === active.id)
    const newIdx = visibleColumns.findIndex((c) => c.field.name === over.id)
    if (oldIdx < 0 || newIdx < 0) return
    const newOrder = arrayMove(visibleColumns.map((c) => c.field.name), oldIdx, newIdx)
    // Append any non-visible columns at the end so colOrder remains complete
    for (const f of fields) {
      if (!newOrder.includes(f.name)) newOrder.push(f.name)
    }
    setColOrder(newOrder)
  }

  // ── Cell editing — branches on the grid's save_mode ──────────────────────
  const saveMode = grid?.save_mode ?? 'batch'

  // ── Undo (Ctrl+Z) ────────────────────────────────────────────────────────
  // A bounded stack of edit batches; one entry per stageOrCommit(-Many) call,
  // so a paste or a fill-down undoes as the single action the user performed.
  //
  // Scope limit: undo covers *unsaved* edits only. In `cell` mode an edit is
  // already a committed PATCH, and reversing it would mean issuing a
  // compensating write — a second audit-logged change that silently disagrees
  // with the user's mental model of "undo". So the stack is simply never fed
  // in cell mode, and the toolbar button says why it's disabled.
  const UNDO_LIMIT = 50
  const undoStackRef = useRef<{ recordId: string; column: string; previous: unknown }[][]>([])
  // Guards against an undo's own writes pushing themselves back onto the stack.
  const applyingUndoRef = useRef(false)
  // Mirrors the stack depth into render state — the ref alone can't re-enable
  // the toolbar button.
  const [undoDepth, setUndoDepth] = useState(0)
  const undoEnabled = saveMode !== 'cell'

  // While non-null, pushes accumulate here instead of landing on the stack —
  // so a paste or a fill-down, which writes one row at a time, still undoes
  // as the single action the user performed.
  const undoBatchRef = useRef<{ recordId: string; column: string; previous: unknown }[] | null>(null)

  const pushUndo = (cells: { recordId: string; column: string; previous: unknown }[]) => {
    if (!undoEnabled || applyingUndoRef.current || cells.length === 0) return
    if (undoBatchRef.current) { undoBatchRef.current.push(...cells); return }
    const stack = undoStackRef.current
    stack.push(cells)
    if (stack.length > UNDO_LIMIT) stack.shift()
    setUndoDepth(stack.length)
  }

  /** Run a multi-row edit so it lands on the undo stack as one step. */
  const withUndoBatch = (fn: () => void) => {
    if (!undoEnabled || undoBatchRef.current) { fn(); return }
    undoBatchRef.current = []
    let cells: typeof undoBatchRef.current = []
    try {
      fn()
    } finally {
      cells = undoBatchRef.current
      undoBatchRef.current = null
    }
    if (cells?.length) pushUndo(cells)
  }

  // A commit makes everything below it permanent, so the stack that described
  // "how to get back to the last saved state" no longer applies.
  const clearUndo = () => {
    if (undoStackRef.current.length === 0) return
    undoStackRef.current = []
    setUndoDepth(0)
  }

  // Helper used by every editor flavor (text input, lookup picker, etc.).
  // In cell mode it fires immediately; in row/batch mode it stages the
  // value into the pending buffer and waits for an explicit commit.
  // Pass keepEditing=true when called from moveCell so setEditingCell(null)
  // doesn't race with the subsequent setEditingCell(nextCell).
  const stageOrCommit = (recordId: string, column: string, value: unknown, keepEditing = false) => {
    pushUndo([{ recordId, column, previous: cellValueFor(recordId, column) }])
    // Staged rows buffer into their own values in EVERY save mode (cell mode
    // included) — there is no server record to PATCH until the row commits.
    if (isStagedId(recordId)) {
      updateStagedRows((rows) => rows.map((s) =>
        s.tempId === recordId ? { ...s, values: { ...s.values, [column]: value }, errors: undefined } : s))
      setRowErrors((prev) => { const n = { ...prev }; delete n[recordId]; return n })
      if (!keepEditing) {
        setEditingCell(null)
        setCellDraft('')
      }
      return
    }
    if (saveMode === 'cell') {
      updateCellMutation.mutate({ recordId, data: { [column]: value } })
      return
    }
    // Clear any row-level error for this record when the user makes a new edit.
    setRowErrors((prev) => { const n = { ...prev }; delete n[recordId]; return n })
    setPending((prev) => {
      const row = { ...(prev[recordId] ?? {}) }
      row[column] = value
      return { ...prev, [recordId]: row }
    })
    if (!keepEditing) {
      setEditingCell(null)
      setCellDraft('')
    }
  }

  // Like stageOrCommit but writes several columns in one go — used when a
  // lookup pick auto-fills mapped grid columns (PITAI-306), so cell mode
  // sends a single PATCH instead of one per column.
  const stageOrCommitMany = (recordId: string, patch: Record<string, unknown>) => {
    if (Object.keys(patch).length === 0) return
    pushUndo(Object.keys(patch).map((column) => ({
      recordId, column, previous: cellValueFor(recordId, column),
    })))
    if (isStagedId(recordId)) {
      updateStagedRows((rows) => rows.map((s) =>
        s.tempId === recordId ? { ...s, values: { ...s.values, ...patch }, errors: undefined } : s))
      setRowErrors((prev) => { const n = { ...prev }; delete n[recordId]; return n })
      setEditingCell(null)
      setCellDraft('')
      return
    }
    if (saveMode === 'cell') {
      updateCellMutation.mutate({ recordId, data: patch })
      return
    }
    setRowErrors((prev) => { const n = { ...prev }; delete n[recordId]; return n })
    setPending((prev) => ({ ...prev, [recordId]: { ...(prev[recordId] ?? {}), ...patch } }))
    setEditingCell(null)
    setCellDraft('')
  }

  // Resolve a lookup column name (value / label / extra) from a picked option.
  const lookupValueFor = (o: LookupOption, source: string): unknown =>
    source === 'value' ? o.value : source === 'label' ? o.label : o.extras?.[source]

  // Apply a lookup→grid column mapping when an option is picked: write the
  // lookup column itself plus every mapped target column in one update.
  const applyLookupPick = (recordId: string, column: string, o: LookupOption, override: ColumnOverride) => {
    // Field-level fills first (what the server applies on save), then any
    // legacy per-grid map on top.
    const patch: Record<string, unknown> = { [column]: o.value, ...linkFillPatch(fieldNamed(column), o) }
    for (const m of override.lookup_field_map ?? []) {
      if (m.source && m.target && !m.hidden) patch[m.target] = lookupValueFor(o, m.source)
    }
    stageOrCommitMany(recordId, patch)
  }

  // Apply a relation→grid "join" mapping when a related record is picked: write
  // the FK id itself plus every mapped column pulled from that linked record.
  const applyRelationPick = (
    recordId: string, column: string, picked: Record<string, unknown>, override: ColumnOverride,
  ) => {
    // The current grid row (fetched, pinned, or staged) — lets a mapping pull
    // a column from THIS table too (source columns can come from either the
    // linked record or this row).
    const currentRow = findDisplayRecord(recordId) ?? {}
    const patch: Record<string, unknown> = {
      [column]: String(picked['id'] ?? ''),
      ...linkFillPatch(fieldNamed(column), picked),
    }
    for (const m of override.relation_field_map ?? []) {
      if (!m.source || !m.target || m.hidden) continue
      // Prefer the picked linked record's column; fall back to this row's.
      patch[m.target] = m.source in picked ? picked[m.source] ?? '' : currentRow[m.source] ?? ''
    }
    stageOrCommitMany(recordId, patch)
  }

  // Row commit — one PATCH per record with all its pending columns.
  // Used by `row` mode on row-exit and by `batch` mode for each pending row.
  const commitPendingForRecord = (recordId: string) => {
    const data = pending[recordId]
    if (!data || Object.keys(data).length === 0) return
    clearUndo()
    updateCellMutation.mutate({ recordId, data })
    setPending((prev) => {
      const next = { ...prev }
      delete next[recordId]
      return next
    })
  }

  // Batch commit — fires per-row PATCHes in parallel for everything pending.
  // Valid rows save; failing rows stay pending and are highlighted in red so
  // the user can fix and retry without losing the successful saves. Staged
  // NEW rows commit first (each is its own POST; failures keep the row staged
  // with its errors, handled inside commitStagedRow).
  const commitAllPending = async () => {
    clearUndo()
    const staged = [...stagedRowsRef.current]
    if (staged.length > 0) {
      await Promise.allSettled(staged.map((s) => commitStagedRow(s.tempId)))
    }
    const ids = Object.keys(pending)
    if (ids.length === 0) return
    const results = await Promise.allSettled(
      ids.map((rid) => tablesApi.updateRecord(orgId!, grid!.table_id, rid, pending[rid])),
    )
    // Keep pinned overlay copies in sync with the PATCH responses.
    results.forEach((r) => { if (r.status === 'fulfilled') refreshPinnedRecord(r.value) })
    const failures = results
      .map((r, i) => (r.status === 'rejected' ? { rid: ids[i], reason: r.reason } : null))
      .filter((x): x is { rid: string; reason: unknown } => x !== null)
    const failedIds = new Set(failures.map((f) => f.rid))
    // Refresh data for rows that saved successfully (remove them from pending).
    qc.invalidateQueries({ queryKey: ['data-grid-records', gridId] })
    if (failures.length) {
      const newRowErrors: Record<string, string> = {}
      failures.forEach((f) => {
        newRowErrors[f.rid] = extractApiError(f.reason as Parameters<typeof extractApiError>[0])
      })
      setRowErrors((prev) => ({ ...prev, ...newRowErrors }))
      const msgs = failures.map((f) => newRowErrors[f.rid])
      setSaveError(msgs.length === 1 ? msgs[0] : `Save failed for ${failures.length} row${failures.length === 1 ? '' : 's'}:\n  • ${msgs.join('\n  • ')}`)
      // Keep only failing rows pending so the user can fix and retry.
      setPending((prev) => Object.fromEntries(Object.entries(prev).filter(([k]) => failedIds.has(k))))
      return
    }
    setPending({})
    // Staged rows that failed their own commit above keep their errors.
    setRowErrors((prev) => Object.fromEntries(Object.entries(prev).filter(([k]) => isStagedId(k))))
    if (stagedRowsRef.current.length === 0) setSaveError(null)
  }

  // Revert the most recent edit batch. Replays the captured previous values
  // through the normal staging path (one call per row, so the pending buffer
  // and staged rows stay consistent) with the recorder muted.
  const undoLast = () => {
    const entry = undoStackRef.current.pop()
    setUndoDepth(undoStackRef.current.length)
    if (!entry) return
    const byRow = new Map<string, Record<string, unknown>>()
    // Later cells in the batch overwrite earlier ones for the same address;
    // taking the FIRST capture is what restores the pre-batch value.
    for (const c of entry) {
      const row = byRow.get(c.recordId) ?? {}
      if (!(c.column in row)) row[c.column] = c.previous
      byRow.set(c.recordId, row)
    }
    applyingUndoRef.current = true
    try {
      for (const [recordId, patch] of byRow) stageOrCommitMany(recordId, patch)
    } finally {
      applyingUndoRef.current = false
    }
  }

  // Drop a single staged row. Confirms only when the user actually typed
  // something into it — the auto-seeded parent FK doesn't count as work,
  // same rule `discardAllPending` applies to the whole buffer.
  const discardStagedRow = (tempId: string) => {
    const staged = stagedRowsRef.current.find((s) => s.tempId === tempId)
    const typed = staged && Object.entries(staged.values).some(([k, v]) =>
      !(parentScopeActive && k === parentFkColumn) && v != null && String(v) !== '')
    if (typed && !window.confirm('Discard this unsaved row?')) return
    updateStagedRows((rows) => rows.filter((s) => s.tempId !== tempId))
    setRowErrors((prev) => { const n = { ...prev }; delete n[tempId]; return n })
    setSelectedCell((cur) => (cur?.recordId === tempId ? null : cur))
    setEditingCell((cur) => (cur?.recordId === tempId ? null : cur))
  }

  const discardAllPending = () => {
    // Typed-in staged rows are real user work — confirm before dropping them
    // (the auto-seeded parent FK doesn't count as typed data).
    const typed = stagedRowsRef.current.filter((s) =>
      Object.entries(s.values).some(([k, v]) =>
        !(parentScopeActive && k === parentFkColumn) && v != null && String(v) !== ''))
    if (typed.length > 0 && !window.confirm(
      `Discard ${typed.length} unsaved new record${typed.length === 1 ? '' : 's'}?`)) return
    setPending({})
    setRowErrors({})
    updateStagedRows(() => [])
    setSelectedCell((cur) => (cur && isStagedId(cur.recordId) ? null : cur))
    setEditingCell((cur) => (cur && isStagedId(cur.recordId) ? null : cur))
  }
  const pendingCount = useMemo(() => {
    let n = 0
    for (const rid of Object.keys(pending)) n += Object.keys(pending[rid]).length
    return n
  }, [pending])
  const pendingRowCount = Object.keys(pending).length
  const hasUnsaved = pendingRowCount > 0 || stagedRows.length > 0

  // Native tab-close / reload prompt while anything is unsaved (same pattern
  // as TablePage's schema-edit guard).
  useEffect(() => {
    if (!hasUnsaved) return
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [hasUnsaved])

  // ── Staged new rows ───────────────────────────────────────────────────────

  // Columns a staged row must fill before it can POST — mirrors the backend's
  // required check (record_service._get_required_field_names: is_required
  // minus system/PK/formula) minus columns the server fills or the user can't
  // edit (sequence, read-only, role-restricted, server-side default_value).
  // Deliberately does NOT exclude grid-hidden columns: a required column
  // hidden from the grid should surface as a validation error, not a
  // mystifying server rejection.
  const requiredColumns = useMemo(() => fields.filter((f) => {
    if (!f.is_required || f.is_system || f.is_primary_key) return false
    if (f.field_type === 'formula' || f.field_type === 'sequence') return false
    if (f.is_readonly) return false
    if (f.default_value != null && String(f.default_value) !== '') return false
    const sec = fieldSecByName.get(f.name)
    return !sec?.hidden && !sec?.readonly
  }), [fields, fieldSecByName])

  const validateStagedRow = (staged: StagedRow): Record<string, string> => {
    const errors: Record<string, string> = {}
    for (const f of requiredColumns) {
      const v = staged.values[f.name]
      if (v == null || String(v).trim() === '') errors[f.name] = 'Value required'
    }
    return errors
  }

  // Columns whose values must be unique across the table (user-editable ones
  // only — sequence/formula/system are server-assigned and can't conflict).
  const uniqueColumns = useMemo(() => fields.filter((f) =>
    f.is_unique && !f.is_system && !f.is_primary_key
    && f.field_type !== 'formula' && f.field_type !== 'sequence'), [fields])

  const UNIQUE_ERROR = 'Value must be unique — it already exists on another record'

  // Ask the server whether an existing record already holds one of this
  // staged row's unique-column values. The column filter is a LIKE-contains
  // (superset of exact match), so candidates are verified for exact equality
  // here. Best-effort: offline or a failed lookup falls through — the DB
  // unique index stays the backstop (its violation is translated in the
  // commit's catch below).
  const checkUniqueConflicts = async (staged: StagedRow): Promise<Record<string, string>> => {
    const errors: Record<string, string> = {}
    if (!isOnline) return errors
    for (const f of uniqueColumns) {
      const v = staged.values[f.name]
      if (v == null || String(v).trim() === '') continue
      try {
        const res = await tablesApi.listRecords(orgId!, grid!.table_id, {
          filter_col: f.name, filter_val: String(v), page_size: 100,
        })
        if (res.items.some((r) => String((r as Record<string, unknown>)[f.name] ?? '') === String(v))) {
          errors[f.name] = UNIQUE_ERROR
        }
      } catch { /* non-text columns can reject LIKE; the DB constraint decides */ }
    }
    return errors
  }

  // Stage a new row (nothing POSTs yet). In parent-scope (embedded form
  // attachment) mode the FK column is seeded so the row belongs to the parent
  // and survives the forced filter once saved.
  const addStagedRow = (anchorId: string | 'top', initialValues: Record<string, unknown> = {}): string => {
    const tempId = newStagedId()
    const values = { ...initialValues }
    // Preview field defaults ({{current_user}}, {{today}}, literals) and the
    // name/email of a defaulted user column so the user sees what the new row
    // will hold. The server applies the same defaults (plus default rules)
    // on save, so anything not previewed here is still filled.
    for (const f of fields) {
      if (f.is_system || f.is_primary_key || f.is_readonly || !f.default_value) continue
      if (values[f.name] != null && values[f.name] !== '') continue
      const resolved = resolveDefaultValue(f.default_value, { currentUser })
      if (resolved != null) values[f.name] = resolved
    }
    if (currentUser?.id) {
      for (const f of fields) {
        if (!isUserReference(f) || values[f.name] !== currentUser.id) continue
        for (const [col, v] of Object.entries(userAutoFillPatch(f, currentUser))) {
          if (v && (values[col] == null || values[col] === '')) values[col] = v
        }
      }
    }
    // No FK seed under deferred create — there is no parent id yet. The host
    // supplies it when it commits the rows after the parent save returns.
    if (parentScopeActive && !deferCreate && values[parentFkColumn!] === undefined) {
      values[parentFkColumn!] = parentRecordId!
    }
    updateStagedRows((rows) => [...rows, { tempId, values, anchorId }])
    return tempId
  }


  // POST a staged row. Returns true when the record saved. Validation failure
  // keeps the row staged with per-cell errors; API failure keeps it staged
  // with the server's message. On success the saved record is pinned at the
  // row's anchor so it stays visible even when the active search/filter
  // wouldn't return it.
  const commitStagedRow = async (tempId: string): Promise<boolean> => {
    if (committingStagedRef.current.has(tempId)) return false
    const staged = stagedRowsRef.current.find((s) => s.tempId === tempId)
    if (!staged) return false
    const errors = validateStagedRow(staged)
    if (Object.keys(errors).length > 0) {
      updateStagedRows((rows) => rows.map((s) => (s.tempId === tempId ? { ...s, errors } : s)))
      setRowErrors((prev) => ({ ...prev, [tempId]: `Required: ${Object.keys(errors).join(', ')}` }))
      return false
    }
    // Deferred create: validation above still runs so required-cell errors
    // surface as the user types, but the row stays staged — the host POSTs it
    // once the parent exists and there's an FK to attach.
    if (deferCreate) return false
    // In-flight from here: the uniqueness pre-check awaits the server, and a
    // row-exit commit racing a Save click must not start a second POST.
    committingStagedRef.current.add(tempId)
    try {
      const uniqueErrors = await checkUniqueConflicts(staged)
      if (Object.keys(uniqueErrors).length > 0) {
        updateStagedRows((rows) => rows.map((s) => (s.tempId === tempId ? { ...s, errors: uniqueErrors } : s)))
        setRowErrors((prev) => ({ ...prev, [tempId]: `Must be unique: ${Object.keys(uniqueErrors).join(', ')}` }))
        return false
      }
      updateStagedRows((rows) => rows.map((s) => (s.tempId === tempId ? { ...s, saving: true } : s)))
      const { record, queued } = await offlineCreateRecord(qc, orgId!, grid!.table_id, staged.values)
      setPinnedRecords((prev) => {
        const next = new Map(prev)
        next.set(String(record.id), { record, afterId: staged.anchorId })
        return next
      })
      updateStagedRows((rows) => rows.filter((s) => s.tempId !== tempId))
      // Id swap: anything targeting the staged row now targets the saved
      // record (an open editor closes — its draft belonged to the temp id).
      setSelectedCell((cur) => (cur?.recordId === tempId ? { ...cur, recordId: String(record.id) } : cur))
      setActiveRowId((cur) => (cur === tempId ? String(record.id) : cur))
      setEditingCell((cur) => (cur?.recordId === tempId ? null : cur))
      setRowErrors((prev) => { const n = { ...prev }; delete n[tempId]; return n })
      setSaveError(null)
      qc.invalidateQueries({ queryKey: ['data-grid-records', gridId] })
      if (queued) toast({ title: 'Saved offline', description: 'Will sync when you reconnect.' })
      return true
    } catch (e) {
      let msg = extractApiError(e as Parameters<typeof extractApiError>[0])
      // TOCTOU backstop: a conflicting record created between the pre-check
      // and the INSERT surfaces as a raw DB unique violation — translate it
      // to the same per-cell error instead of showing SQL to the user.
      const uq = /duplicate key value violates unique constraint[\s\S]*?Key \("?(\w+)"?\)=/.exec(msg)
      const conflictCol = uq?.[1]
      updateStagedRows((rows) => rows.map((s) => (s.tempId === tempId
        ? { ...s, saving: false, ...(conflictCol ? { errors: { [conflictCol]: UNIQUE_ERROR } } : {}) }
        : s)))
      if (conflictCol) msg = `Must be unique: ${conflictCol}`
      setRowErrors((prev) => ({ ...prev, [tempId]: msg }))
      setSaveError(msg)
      return false
    } finally {
      committingStagedRef.current.delete(tempId)
    }
  }

  // Duplicate an existing record into a staged row directly under it. Copies
  // every editable stored value; server-assigned / computed / restricted
  // columns are skipped (formula & sequence get fresh values on save), and so
  // are unique columns — a copied unique value can never save, so the cell
  // starts blank for the user to fill in.
  const duplicateRecord = (source: Record<string, unknown>) => {
    const values: Record<string, unknown> = {}
    for (const f of fields) {
      if (SYSTEM_AUDIT_COLUMNS.has(f.name) || f.is_system || f.is_primary_key) continue
      if (f.field_type === 'formula' || f.field_type === 'sequence') continue
      if (f.is_readonly || f.is_unique) continue
      const sec = fieldSecByName.get(f.name)
      if (sec?.hidden || sec?.readonly) continue
      const v = source[f.name]
      if (v !== undefined && v !== null) values[f.name] = v
    }
    if (parentScopeActive) values[parentFkColumn!] = parentRecordId!
    addStagedRow(String(source.id), values)
  }

  // Selection-bar Duplicate: stage a copy under every selected row (display
  // order), then clear the selection — the staged copies then follow the
  // normal save/discard flow.
  const duplicateSelected = () => {
    for (const dr of displayRows) {
      if (dr.kind === 'staged') continue
      if (selectedIds.has(String(dr.record.id))) duplicateRecord(dr.record)
    }
    setSelectedIds(new Set())
  }

  // Select a cell + keep the row-exit watcher in sync (mirrors the row's
  // own onClick, which keyboard navigation never triggers).
  const applySelection = (recordId: string, column: string, extend = false) => {
    // Extending keeps (or, on the first Shift move, pins) the anchor; any
    // plain selection collapses the range back to one cell.
    setSelectionAnchor((cur) => (extend ? (cur ?? selectedCell) : null))
    setSelectedCell({ recordId, column })
    if (isEditable) setActiveRowId(recordId)
  }

  // Single click: select only. Commits any editor still open on a DIFFERENT
  // cell first (its blur usually got there already; this is the fallback for
  // paths that skip blur-commit, e.g. clicking away while the date editor's
  // calendar is open).
  const selectCell = (recordId: string, column: string, extend = false) => {
    // Shift+Click extends the existing selection rather than replacing it —
    // no editor is open in that case (a click that lands on a range is a
    // selection gesture), so the commit dance below is skipped.
    if (extend && selectedCell && !editingCell) {
      applySelection(recordId, column, true)
      return
    }
    const editing = editingCell
    if (editing && (editing.recordId !== recordId || editing.column !== column)) {
      // In cell mode the blur-commit's PATCH may still be in flight (onSuccess
      // closes the editor) — committing again would double-write the record.
      if (!(saveMode === 'cell' && updateCellMutation.isPending)) commitCellEdit()
      // A refused commit (invalid date text) or an in-flight cell-mode PATCH
      // leaves editingCell set — clicking away is an implicit close either
      // way. A successful commit already queued its own close; this no-ops.
      setEditingCell((cur) => (cur === editing ? null : cur))
      setCellDraft('')
    }
    applySelection(recordId, column)
  }

  // Stage a new row at the top of the grid and put the cursor in its first
  // editable cell so the user can start typing immediately. Nothing saves
  // until the row passes required-field validation and commits (row exit /
  // Save / Save all, per save mode). Shared by the toolbar's Add button and
  // the empty state's call to action so the two can't drift apart.
  const addRecordAndFocus = () => {
    const tempId = addStagedRow('top')
    const first = editableColumns[0]
    if (first) applySelection(tempId, first.field.name)
  }

  // Open the editor on a cell (dblclick / Enter / F2 / typed character). A
  // seed char becomes the whole draft here, synchronously — the draft-init
  // effect skips seeded opens.
  const beginEdit = (recordId: string, column: string, seed?: string) => {
    applySelection(recordId, column)
    if (seed !== undefined) setCellDraft(seed)
    setEditingCell({ recordId, column, seed })
  }

  // `draftOverride` carries a value picked inside an editor this same tick
  // (calendar day click) that hasn't round-tripped through cellDraft yet.
  const commitCellEdit = (keepEditing = false, draftOverride?: string) => {
    if (!editingCell) return
    const rec = findDisplayRecord(editingCell.recordId)
    if (!rec) return
    const draft = draftOverride ?? cellDraft
    // Date/datetime cells: normalise the typed text to the stored ISO shape
    // before staging — empty clears the value, unparseable text is a no-op
    // (the editor is showing its invalid state; don't stage garbage).
    const ft = effectiveTypeFor(editingCell.column)
    let next: unknown = draft
    if (ft === 'date' || ft === 'datetime' || ft === 'timestamptz') {
      if (draft.trim() === '') {
        next = null
      } else {
        const d = ft === 'date' ? parseDateText(draft) : parseDateTimeText(draft)
        if (!d) return
        next = ft === 'date' ? toIsoDate(d) : toIsoDateTime(d)
      }
    }
    const original = rec[editingCell.column]
    // Effective current value is whatever's pending, then the server value.
    const pendingRow = pending[editingCell.recordId]
    const effective = pendingRow && editingCell.column in pendingRow
      ? pendingRow[editingCell.column]
      : original
    if (String(effective ?? '') === String(next ?? '')) {
      if (!keepEditing) setEditingCell(null)
      return
    }
    stageOrCommit(editingCell.recordId, editingCell.column, next, keepEditing)
  }

  // True while Tab is moving focus between cells. The just-unmounted editor's
  // onBlur fires synchronously during the re-render; this flag tells it to skip
  // its commit so it doesn't write the old draft into the newly-focused cell.
  const movingCellRef = useRef(false)

  const handleEditorBlur = () => {
    if (movingCellRef.current) return
    commitCellEdit()
  }

  // Tab / Shift+Tab moves to the next / previous editable cell, wrapping to
  // the next/previous row at the ends. `edit: true` (from an open inline
  // editor) commits the draft and opens the editor on the target cell — past
  // the last (or before the first) row it just closes the editor. `edit:
  // false` (Tab on a selected-but-not-editing cell) only moves the selection.
  const moveCell = (dir: 1 | -1, opts: { edit: boolean } = { edit: true }) => {
    const anchor = opts.edit ? editingCell : selectedCell
    if (!anchor) return
    const cols = editableColumns
    const colIdx = cols.findIndex((c) => c.field.name === anchor.column)
    const rowIdx = displayRowIds.indexOf(anchor.recordId)
    if (colIdx === -1 || rowIdx === -1) return

    let nextCol = colIdx + dir
    let nextRow = rowIdx
    if (nextCol >= cols.length) { nextCol = 0; nextRow += 1 }
    else if (nextCol < 0) { nextCol = cols.length - 1; nextRow -= 1 }

    if (!opts.edit) {
      if (nextRow < 0 || nextRow >= displayRowIds.length) return
      applySelection(displayRowIds[nextRow], cols[nextCol].field.name)
      return
    }

    // Persist the current cell's draft before moving; keepEditing=true
    // suppresses setEditingCell(null) so it doesn't race with the next set.
    commitCellEdit(true)

    movingCellRef.current = true
    if (nextRow < 0 || nextRow >= displayRowIds.length) {
      setEditingCell(null)
    } else {
      setEditingCell({ recordId: displayRowIds[nextRow], column: cols[nextCol].field.name })
      applySelection(displayRowIds[nextRow], cols[nextCol].field.name)
    }
    // Reset after the synchronous blur of the old editor has run.
    setTimeout(() => { movingCellRef.current = false }, 0)
  }

  // Arrow-key navigation moves the selection across ALL visible columns and
  // rows — read-only cells are selectable so their values can be copied.
  // Clamps at the grid edges (no wrap), matching spreadsheet behavior.
  const moveSelection = (dRow: number, dCol: number, extend = false) => {
    if (!selectedCell) return
    const colIdx = visibleColumns.findIndex((c) => c.field.name === selectedCell.column)
    const rowIdx = displayRowIds.indexOf(selectedCell.recordId)
    if (colIdx === -1 || rowIdx === -1) return
    const nextCol = Math.max(0, Math.min(visibleColumns.length - 1, colIdx + dCol))
    const nextRow = Math.max(0, Math.min(displayRowIds.length - 1, rowIdx + dRow))
    if (nextCol === colIdx && nextRow === rowIdx) return
    applySelection(displayRowIds[nextRow], visibleColumns[nextCol].field.name, extend)
  }

  // ── Clipboard & block edits ──────────────────────────────────────────────

  /** One value as a TSV field. A tab or newline inside a value would break the
   *  row/column framing Excel and Sheets parse back, so they collapse to
   *  spaces — lossy, but only for whitespace that was never visible in the
   *  one-line cell it came from. */
  const tsvCell = (v: unknown) => String(v ?? '').replace(/[\t\r\n]+/g, ' ')

  // Ctrl+C. A single cell copies its raw (pending-first) value losslessly —
  // not the formatted display text. A range copies as TSV, the format Excel
  // and Sheets both paste back as a grid.
  const copySelection = () => {
    if (!selectedCell) return
    const text = isMultiCellSelection
      ? rangeRowIds()
        .map((rid) => rangeColumns().map((c) => tsvCell(cellValueFor(rid, c.field.name))).join('\t'))
        .join('\n')
      : String(cellValueFor(selectedCell.recordId, selectedCell.column) ?? '')
    void navigator.clipboard?.writeText(text).catch(() => {})
  }

  /** Can a block edit write this column at all? Mirrors the per-cell rules the
   *  keyboard handler uses. Widget-driven cells (linked form, file, svg) and
   *  computed columns own their own value and are skipped, never overwritten. */
  const isBlockWritable = (col: { field: FieldLite; override: ColumnOverride }) => {
    const kind = editorKindFor(col.field, col.override)
    return isCellEditable(col.field.name, col.override, colTypeOf(col.field, col.override))
      && kind !== 'none' && kind !== 'widget'
  }

  /** Pasted text → stored value. Returns `undefined` when the text can't be
   *  represented in this column, so the caller skips the cell instead of
   *  writing something the server rejects or — worse — silently coerces
   *  ("abc" landing in a number column as 0). */
  const coercePasted = (text: string, fieldType: string): unknown | undefined => {
    const t = text.trim()
    if (t === '') return null
    if (fieldType === 'boolean') {
      if (/^(true|t|yes|y|1)$/i.test(t)) return true
      if (/^(false|f|no|n|0)$/i.test(t)) return false
      return undefined
    }
    if (NUMERIC_FIELD_TYPES.has(fieldType)) {
      // Strip the formatting a spreadsheet adds on copy: "$1,234.50", "12%".
      const n = Number(t.replace(/[$,\s]/g, '').replace(/%$/, ''))
      return Number.isFinite(n) ? n : undefined
    }
    if (fieldType === 'date' || fieldType === 'datetime' || fieldType === 'timestamptz') {
      const d = fieldType === 'date' ? parseDateText(t) : parseDateTimeText(t)
      if (!d) return undefined
      return fieldType === 'date' ? toIsoDate(d) : toIsoDateTime(d)
    }
    return t
  }

  /** Write a rectangle of values. One `stageOrCommitMany` per row, so `cell`
   *  mode issues one PATCH per row rather than one per cell, and the whole
   *  rectangle lands on the undo stack as a single step.
   *
   *  `valueAt` returns `undefined` for "nothing supplied here" (a ragged
   *  clipboard row), which is not a skip. `coerce` is on for pasted text and
   *  off for values already in the grid's own stored shape (fill-down), which
   *  must not be re-parsed. */
  const applyBlock = (
    rowIds: string[],
    cols: { field: FieldLite; override: ColumnOverride }[],
    valueAt: (rowIdx: number, colIdx: number) => unknown,
    opts: { coerce: boolean },
  ) => {
    let written = 0
    let skipped = 0
    withUndoBatch(() => {
      rowIds.forEach((rid, r) => {
        const patch: Record<string, unknown> = {}
        cols.forEach((col, c) => {
          const raw = valueAt(r, c)
          if (raw === undefined) return
          if (!isBlockWritable(col)) { skipped++; return }
          const next = opts.coerce
            ? coercePasted(String(raw), colTypeOf(col.field, col.override))
            : raw
          if (next === undefined) { skipped++; return }
          // Unchanged cells stay clean — otherwise a paste marks the whole
          // block dirty and the pending count stops meaning anything.
          if (String(cellValueFor(rid, col.field.name) ?? '') === String(next ?? '')) return
          patch[col.field.name] = next
          written++
        })
        if (Object.keys(patch).length) stageOrCommitMany(rid, patch)
      })
    })
    return { written, skipped }
  }

  /** Report a block edit. Skips are worth saying out loud: a silently dropped
   *  cell looks exactly like a paste that worked. */
  const reportBlockEdit = (verb: string, { written, skipped }: { written: number; skipped: number }) => {
    if (written === 0 && skipped === 0) return
    toast({
      title: written > 0 ? `${verb} ${written} cell${written === 1 ? '' : 's'}` : `Nothing to ${verb.toLowerCase()}`,
      description: skipped > 0
        ? `${skipped} cell${skipped === 1 ? '' : 's'} skipped — read-only column, or a value that column can't hold.`
        : undefined,
    })
  }

  // Ctrl+V. Parses the clipboard as TSV and writes it anchored at the
  // selection's top-left.
  const pasteIntoSelection = async () => {
    if (!selectedCell || !selectionRange || !(grid?.is_editable ?? true)) return
    let text = ''
    try {
      text = await navigator.clipboard.readText()
    } catch {
      // Firefox and any non-secure context refuse readText outright. Say so —
      // otherwise Ctrl+V looks broken rather than blocked.
      toast({
        title: 'Paste needs clipboard access',
        description: 'This browser blocked reading the clipboard. Allow clipboard access for this site and try again.',
      })
      return
    }
    if (!text) return
    // Excel and Sheets both terminate the block with a newline; that's a
    // terminator, not an extra empty row.
    const matrix = text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n').map((line) => line.split('\t'))
    const single = matrix.length === 1 && matrix[0].length === 1
    // One copied value fills the whole selected range — the spreadsheet
    // convention. Otherwise the clipboard's own shape wins, clamped to the
    // grid: a paste never invents rows or columns.
    const height = single ? selectionRange.bottom - selectionRange.top + 1 : matrix.length
    const width = single ? selectionRange.right - selectionRange.left + 1 : matrix[0].length
    const rowIds = displayRowIds.slice(selectionRange.top, selectionRange.top + height)
    const cols = visibleColumns.slice(selectionRange.left, selectionRange.left + width)
    if (!rowIds.length || !cols.length) return
    const result = applyBlock(rowIds, cols, (r, c) => (single ? matrix[0][0] : matrix[r]?.[c]), { coerce: true })
    // Leave the pasted rectangle selected, so it's obvious what changed and a
    // follow-up Ctrl+Z / Ctrl+C acts on exactly that block.
    setSelectionAnchor({ recordId: rowIds[0], column: cols[0].field.name })
    applySelection(rowIds[rowIds.length - 1], cols[cols.length - 1].field.name, true)
    reportBlockEdit('Pasted', result)
  }

  // Ctrl+D. Copies the selection's top row down over the rest. With no range,
  // fills from the selected cell to the last row on the page — the "apply this
  // to everything below" users reach for.
  const fillDown = () => {
    if (!selectedCell || !selectionRange || !(grid?.is_editable ?? true)) return
    const bottom = isMultiCellSelection ? selectionRange.bottom : displayRowIds.length - 1
    const rowIds = displayRowIds.slice(selectionRange.top, bottom + 1)
    if (rowIds.length < 2) return
    const cols = visibleColumns.slice(selectionRange.left, selectionRange.right + 1)
    const source = rowIds[0]
    // Stored values, written straight through — re-parsing them as text would
    // round-trip dates and numbers through a formatter for no reason.
    const result = applyBlock(rowIds.slice(1), cols,
      (_r, c) => cellValueFor(source, cols[c].field.name) ?? null, { coerce: false })
    reportBlockEdit('Filled', result)
  }

  // Keyboard interaction for a SELECTED, not-editing cell. Keys typed inside
  // an open editor bubble up through the <td> — the editingCell guard keeps
  // this handler from double-acting on them.
  const handleCellKeyDown = (
    e: React.KeyboardEvent<HTMLTableCellElement>,
    rid: string,
    field: FieldLite,
    override: ColumnOverride,
  ) => {
    if (editingCell) return
    if (!selectedCell || selectedCell.recordId !== rid || selectedCell.column !== field.name) return
    const ft = (override.field_type_override as string) || field.field_type
    const kind = editorKindFor(field, override)
    const editable = isCellEditable(field.name, override, ft) && kind !== 'none' && kind !== 'widget'
    const effectiveValue = () => {
      const rec = findDisplayRecord(rid)
      const pendingRow = pending[rid]
      return pendingRow && field.name in pendingRow ? pendingRow[field.name] : rec?.[field.name]
    }

    if (e.key === 'Enter' || e.key === 'F2') {
      // No preventDefault when not editable: Enter on a widget cell's own
      // focused button (linked form / file / svg) must keep working natively.
      if (!editable) return
      e.preventDefault()
      if (kind === 'toggle') {
        const cur = effectiveValue()
        const checked = cur === true || cur === 1 || cur === 'true' || cur === 't' || cur === '1'
        stageOrCommit(rid, field.name, !checked)
      } else {
        beginEdit(rid, field.name)
      }
      return
    }
    if (e.ctrlKey || e.metaKey) {
      const k = e.key.toLowerCase()
      if (k === 'c') { e.preventDefault(); copySelection(); return }
      if (k === 'v') { e.preventDefault(); void pasteIntoSelection(); return }
      if (k === 'd') { e.preventDefault(); fillDown(); return }
      if (k === 'a') {
        // Select every cell on the page. Ctrl+A on a focused <td> would
        // otherwise select the whole document's text.
        e.preventDefault()
        if (displayRowIds.length && visibleColumns.length) {
          setSelectionAnchor({ recordId: displayRowIds[0], column: visibleColumns[0].field.name })
          applySelection(
            displayRowIds[displayRowIds.length - 1],
            visibleColumns[visibleColumns.length - 1].field.name,
            true,
          )
        }
        return
      }
      // Ctrl+S / Ctrl+Z are handled on the grid container so they work
      // wherever focus is inside the grid, not just on a selected cell.
    }
    if (e.key === 'Escape') {
      // Collapse a range first, then drop the selection — Escape backs out
      // one step at a time rather than losing the cursor outright.
      if (isMultiCellSelection) setSelectionAnchor(null)
      else setSelectedCell(null)
      return
    }
    if (e.key === 'Tab') {
      e.preventDefault()
      moveCell(e.shiftKey ? -1 : 1, { edit: false })
      return
    }
    if (e.key === 'ArrowUp' || e.key === 'ArrowDown' || e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault()
      moveSelection(
        e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0,
        e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 1 : 0,
        // Shift extends the range instead of moving the selection.
        e.shiftKey,
      )
      return
    }
    // Printable character: open the editor with the char as the fresh draft.
    // Pickers just open (their own search input takes over); booleans ignore
    // typing (Space on the focused checkbox already toggles natively).
    if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (!editable || kind === 'toggle') return
      e.preventDefault()
      beginEdit(rid, field.name, kind === 'picker' ? undefined : e.key)
    }
  }

  // Keep DOM focus on the selected cell while it's not editing, so the <td>
  // keydown handler receives keys (and Escape from a closing editor lands
  // back on the cell).
  useEffect(() => {
    if (selectedCell && !editingCell) selectedTdRef.current?.focus()
  }, [selectedCell, editingCell])

  // Row-exit watcher (only active in `row` mode). When activeRowId changes,
  // commit anything pending on the row we just left.
  useEffect(() => {
    if (saveMode !== 'row') return
    return () => {
      // Cleanup runs on the NEXT render — by that time activeRowId already
      // changed, so we commit the previous-known-active row. Pull it from
      // a closure-captured value via a ref-style trick:
    }
  }, [saveMode])
  const prevActiveRowRef = useRef<string | null>(null)
  useEffect(() => {
    const prev = prevActiveRowRef.current
    prevActiveRowRef.current = activeRowId
    if (!prev || prev === activeRowId) return
    // Leaving a staged NEW row commits it in cell/row modes (batch waits for
    // Save all). Non-blocking: a validation failure just marks the row and
    // lets focus move on. The in-flight guard inside commitStagedRow dedupes
    // this against an explicit Save-button click on the same row.
    if (isStagedId(prev)) {
      if (saveMode !== 'batch' && stagedRowsRef.current.some((s) => s.tempId === prev)) {
        void commitStagedRow(prev)
      }
      return
    }
    if (saveMode === 'row' && pending[prev]) {
      commitPendingForRecord(prev)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeRowId, saveMode])

  // `row` is the display-row's record: a fetched record, a pinned overlay
  // copy, or a staged row's synthetic record ({ id: tempId, ...values }) —
  // one uniform shape so staged/pinned rows reuse every branch below.
  const renderCell = (row: Record<string, unknown>, column: string, override: ColumnOverride, fieldType: string, relatedTableId?: string | null, attachmentStorage?: 'blob' | 'embedded' | null, nativeLookupId?: string | null) => {
    const recordId = String(row.id)
    const rawValue = row[column]
    const staged = isStagedId(recordId)
    // Role field-security for this column (server-computed for the caller).
    const sec = fieldSecByName.get(column)
    const restrictedHidden = !!sec?.hidden
    // A column flagged `read_only` in the grid config is display-only: no
    // inline editor opens and the checkbox is disabled, even when the grid
    // itself is editable. Role-level hidden/read-only restrictions lock the
    // cell the same way. Shared with the <td>-level dblclick/keyboard
    // handlers via isCellEditable so both gates always agree.
    const isEditable = isCellEditable(column, override, fieldType)
    // The displayed value prefers any unsaved staged value over the server
    // value, so users see their changes immediately even before commit.
    const stagedValue = pending[recordId]?.[column]
    const isPendingCell = pending[recordId] && column in (pending[recordId] ?? {})
    const value = isPendingCell ? stagedValue : rawValue
    // A field hidden for this role is masked + locked on this data surface.
    // The server already replaces a populated value with ***** ; render a
    // read-only display and short-circuit every type-specific editor below.
    if (restrictedHidden) {
      return (
        <span className="block truncate text-muted-foreground" title="Hidden by your role's field permissions">
          {value == null || value === '' ? <span className="text-muted-foreground/40">—</span> : '*****'}
        </span>
      )
    }
    // Staged rows have no server-computed values yet: formula shows a blank
    // placeholder, sequence additionally explains itself (assigned on save).
    if (staged && (fieldType === 'formula' || fieldType === 'sequence')) {
      return (
        <span
          className="block truncate text-muted-foreground/40"
          title={fieldType === 'sequence' ? 'Assigned when saved' : undefined}
        >
          —
        </span>
      )
    }
    // Formula eval errors are surfaced via `record._formula_errors` —
    // a parallel dict `{column: error_msg}` populated by apply_formulas
    // when an expression throws. The cell value itself also contains
    // `#ERROR: <msg>` so older code paths still show something useful,
    // but with the structured map we can render a real indicator.
    const formulaError = (row._formula_errors as Record<string, string> | undefined)?.[column]
    if (formulaError) {
      return (
        <span
          title={formulaError}
          className="inline-flex items-center gap-1 text-destructive text-xs font-mono cursor-help"
        >
          <span className="text-[10px] uppercase tracking-widest opacity-80">#ERROR</span>
          <span className="truncate max-w-[200px] opacity-75">{formulaError}</span>
        </span>
      )
    }
    // A linked form opens on cell click — EXCEPT when the column is a
    // multi-select, where the dropdown editor must win. (A column can end up
    // with both a stale `linked_form_id` and a `multi_select` override; without
    // this guard the form button shadows the dropdown and the user can't pick
    // options.) Staged rows skip the form button (there's no record for the
    // popup to load/update yet) and fall through to the plain inline editor.
    if (!staged && override.linked_form_id && fieldType !== 'multi_select') {
      return (
        <button
          onClick={() => setFormPopup({ formId: override.linked_form_id!, recordId, column })}
          className="text-primary hover:underline text-left truncate w-full"
        >
          {value == null || value === '' ? '— open form —' : String(value)}
        </button>
      )
    }
    // Lookup→grid auto-fill on load (PITAI): when this column is a mapped
    // target with no stored value, resolve + display the value from the row's
    // current lookup selection (no pick needed). Skipped while editing the
    // cell so the user can still type/override; once stored, the value wins.
    const autoFill = lookupAutoFillTargets.get(column)
    const isEditingThisCell = editingCell?.recordId === recordId && editingCell.column === column
    if (autoFill && (value == null || value === '') && !isEditingThisCell) {
      const lookupVal = row[autoFill.lookupCol]
      if (lookupVal != null && lookupVal !== '') {
        return (
          <span
            className={cn('block truncate', isEditable && 'cursor-pointer hover:bg-muted/30')}
            title="Auto-filled from the linked lookup"
          >
            <LookupDerivedValue lookupId={autoFill.lookupId} source={autoFill.source} lookupValue={lookupVal} />
          </span>
        )
      }
    }
    // SVG field — same widget as the raw Tables page (thumbnail + pencil
    // opens the markup editor). Previously the grid had no svg branch so
    // SVG values fell through to the generic text cell and the editor
    // was unreachable.
    if (fieldType === 'svg') {
      return (
        <SvgCell
          value={value}
          storageMode={attachmentStorage}
          appId={appId}
          onSave={(v) => stageOrCommit(recordId, column, v)}
        />
      )
    }
    // File attachment — upload / preview / replace / remove. Previously the grid
    // had no `file` branch (only svg), so file columns fell through to the plain
    // text cell and showed no upload control.
    if (fieldType === 'file') {
      return (
        <FileCell
          value={value}
          storageMode={attachmentStorage}
          appId={appId}
          onSave={(v) => stageOrCommit(recordId, column, v)}
        />
      )
    }
    // Boolean / Checkbox — render an actual checkbox (for native boolean
    // columns AND columns overridden to 'boolean'/Checkbox in the grid
    // config). Without this branch the value fell through to the text cell
    // and showed raw true/false. Toggling commits immediately; read-only
    // grids (preview / published) show it disabled.
    if (fieldType === 'boolean') {
      const checked =
        value === true || value === 1 || value === 'true' || value === 't' || value === '1'
      return (
        <input
          type="checkbox"
          checked={checked}
          disabled={!isEditable}
          onChange={(e) => stageOrCommit(recordId, column, e.target.checked)}
          className="h-4 w-4 rounded accent-primary cursor-pointer disabled:cursor-default disabled:opacity-70"
        />
      )
    }
    // Multi-select: a column whose stored type (or override) is `multi_select`
    // renders a multi-pick dropdown sourced from a bound Lookup, storing the
    // chosen values as a comma-separated string. Requires a `lookup_id` for the
    // option source (mirrors the single-lookup branch); without one it falls
    // through to the default text cell rather than showing an empty dropdown.
    if (fieldType === 'multi_select' && override.lookup_id) {
      if (editingCell?.recordId === recordId && editingCell.column === column && isEditable) {
        return (
          <MultiLookupCell
            value={value}
            lookupId={override.lookup_id}
            onSave={(v) => stageOrCommit(recordId, column, v)}
            onBlur={() => { setEditingCell(null); setCellDraft('') }}
            displayColumns={[
              ...fillEntriesOf(fieldNamed(column)).map((e) => e.source_column),
              ...(override.lookup_field_map ?? []).filter((m) => !m.hidden && m.source).map((m) => m.source),
            ]}
          />
        )
      }
      return (
        <span
          className={cn('block truncate', isEditable && 'cursor-pointer hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
        >
          {value == null || value === '' ? (
            <span className="text-muted-foreground/40">—</span>
          ) : (
            <MultiLookupDisplay value={value} lookupId={override.lookup_id} displayStyle={override.display_style} />
          )}
        </span>
      )
    }
    // Lookup: render as a Lookup dropdown (pop-out picker on edit, resolved
    // label at rest). Covers two cases:
    //   1. Native lookup field (field_type === 'lookup'): lookup id lives in
    //      field.formula, passed here as nativeLookupId.
    //   2. Lookup override (field_type_override === 'lookup'): lookup id is
    //      in override.lookup_id (set via the grid builder's column picker).
    // Falls through to text cell when no lookup id is available.
    const effectiveLookupId = override.lookup_id ?? (fieldType === 'lookup' ? nativeLookupId : null)
    if (effectiveLookupId) {
      if (editingCell?.recordId === recordId && editingCell.column === column && isEditable) {
        return (
          <LookupCell
            value={value}
            lookupId={effectiveLookupId}
            // With a column mapping, the pick is handled by onPickedOption
            // (one PATCH for the value + mapped columns). onSave still runs for
            // a plain pick or a "Clear selection" (empty value).
            onSave={(v) => { if (!v || !hasLookupFill(column, override)) stageOrCommit(recordId, column, v) }}
            onPickedOption={(o) => { if (hasLookupFill(column, override)) applyLookupPick(recordId, column, o, override) }}
            onBlur={() => { setEditingCell(null); setCellDraft('') }}
            // Show only the mapped lookup columns in the picker, not every
            // column (PITAI-319). Empty → LookupCell falls back to all columns.
            displayColumns={(override.lookup_field_map ?? []).filter((m) => !m.hidden && m.source).map((m) => m.source)}
          />
        )
      }
      return (
        <span
          className={cn('block truncate', isEditable && 'cursor-pointer hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
        >
          {value == null || value === '' ? (
            <span className="text-muted-foreground/40">—</span>
          ) : (
            <LookupDisplay value={value} lookupId={effectiveLookupId} displayStyle={override.display_style} />
          )}
        </span>
      )
    }
    // Relation render: a foreign-key column (one carrying related_table_id)
    // renders as a Table Link record-picker (on edit) / resolved label (at
    // rest) by DEFAULT — showing a raw record id is never useful. An explicit
    // render override still wins (e.g. override to 'text' to see the raw id),
    // so this auto-relation only kicks in when there's no other override.
    // The table this Table-Link points to: the column's own FK, else the table
    // chosen via the "Related table" override on a non-FK column.
    const relTableId = relatedTableId ?? override.relation_table_id ?? relatedTableByColumnName[column]
    if (relTableId && orgId && (fieldType === 'relation' || !override.field_type_override)) {
      if (editingCell?.recordId === recordId && editingCell.column === column && isEditable) {
        return (
          <RelationPickerCell
            orgId={orgId}
            relatedTableId={relTableId}
            value={String(value ?? '')}
            onCommit={(v) => {
              // When a relation→grid map exists, applyRelationPick (fired via
              // onPickRecord) writes the FK + mapped columns together, so skip
              // the plain single-column commit to avoid a redundant write.
              if (!(v && hasRelationFill(column, override))) stageOrCommit(recordId, column, v)
              setEditingCell(null)
            }}
            onPickRecord={(rec) => {
              if (hasRelationFill(column, override)) applyRelationPick(recordId, column, rec, override)
            }}
            displayField={override.relation_display_field ?? linkOf(fieldNamed(column))?.displayField ?? undefined}
            autoFocus
          />
        )
      }
      return (
        <span
          className={cn('block truncate', isEditable && 'cursor-pointer hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
        >
          {value == null || value === '' ? (
            <span className="text-muted-foreground/40">—</span>
          ) : (
            <RelationDisplay orgId={orgId} relatedTableId={relTableId} recordId={String(value)} displayField={override.relation_display_field ?? linkOf(fieldNamed(column))?.displayField ?? undefined} />
          )}
        </span>
      )
    }
    // User render: resolve an org-member id to the member (name/avatar).
    // Triggered by a `user` render override OR the system audit columns
    // (created_by / updated_by), which are plain `text` columns storing a
    // user id. Audit columns are system-maintained → always read-only display;
    // a `user` override on an editable column gets the member picker on edit.
    if ((fieldType === 'user' || USER_ID_SYSTEM_COLUMNS.includes(column)) && orgId) {
      const isAudit = USER_ID_SYSTEM_COLUMNS.includes(column)
      if (!isAudit && editingCell?.recordId === recordId && editingCell.column === column && isEditable) {
        return (
          <UserPickerCell
            orgId={orgId}
            value={String(value ?? '')}
            onCommit={(v, member) => {
              // A picked user also refreshes the columns its auto-fill names
              // (user_name / user_email) — the server re-applies the same on save.
              const fill = (member || !v)
                ? userAutoFillPatch(fields.find((f) => f.name === column), member ?? null)
                : {}
              if (Object.keys(fill).length) stageOrCommitMany(recordId, { [column]: v, ...fill })
              else stageOrCommit(recordId, column, v)
              setEditingCell(null)
            }}
            autoFocus
          />
        )
      }
      return (
        <span
          className={cn('block truncate', !isAudit && isEditable && 'cursor-pointer hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
        >
          {value == null || value === '' ? (
            <span className="text-muted-foreground/40">—</span>
          ) : (
            <UserDisplay orgId={orgId} userId={String(value)} />
          )}
        </span>
      )
    }
    // Typed display + edit for date / datetime / numeric columns. Without
    // these branches they fell through to the raw text span — ISO date
    // strings and unformatted numbers — in preview / page / published views.
    const isDate = fieldType === 'date'
    const isDateTime = fieldType === 'datetime' || fieldType === 'timestamptz'
    const isNumeric = ['number', 'decimal', 'real', 'double_precision', 'bigint', 'smallint', 'currency'].includes(fieldType)
    if (isDate || isDateTime || isNumeric) {
      const editingThis = editingCell?.recordId === recordId && editingCell.column === column
      if (editingThis && isEditable) {
        if (isNumeric) {
          return (
            <input
              autoFocus
              type="number"
              step={fieldType === 'currency' ? '0.01' : undefined}
              value={cellDraft}
              onChange={(e) => setCellDraft(e.target.value)}
              onBlur={handleEditorBlur}
              onKeyDown={(e) => {
                if (e.key === 'Enter') commitCellEdit()
                else if (e.key === 'Escape') { setEditingCell(null); setCellDraft('') }
                else if (e.key === 'Tab') { e.preventDefault(); moveCell(e.shiftKey ? -1 : 1) }
              }}
              className="h-6 w-full bg-background border border-primary/50 rounded px-1 text-xs text-foreground focus:outline-none"
            />
          )
        }
        // Date / datetime: typeable text input + calendar popover. The draft
        // is free text; commitCellEdit normalises it to the stored ISO shape.
        return (
          <DateCellEditor
            mode={isDate ? 'date' : 'datetime'}
            value={cellDraft}
            onChange={setCellDraft}
            onCommit={(v) => commitCellEdit(false, v)}
            onCancel={() => { setEditingCell(null); setCellDraft('') }}
            onTab={(dir) => moveCell(dir, { edit: true })}
          />
        )
      }
      const display =
        value == null || value === '' ? ''
          : isDate ? formatDate(String(value))
            : isDateTime ? formatDateTime(String(value))
              : fieldType === 'currency' ? formatCurrency(value)
                : formatNumber(value)
      return (
        <span
          className={cn('block truncate', isEditable && 'cursor-text hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
        >
          {display === '' ? <span className="text-muted-foreground/40">—</span> : display}
        </span>
      )
    }
    // Multi-line text — edit in a <textarea> (Enter inserts a newline; commit
    // on blur, Escape cancels). Covers the Text Area type + legacy rich_text.
    if (editingCell?.recordId === recordId && editingCell.column === column && (fieldType === 'textarea' || fieldType === 'rich_text')) {
      return (
        <textarea
          autoFocus
          rows={3}
          value={cellDraft}
          onChange={(e) => setCellDraft(e.target.value)}
          onBlur={handleEditorBlur}
          onKeyDown={(e) => {
            if (e.key === 'Escape') { setEditingCell(null); setCellDraft('') }
            else if (e.key === 'Tab') { e.preventDefault(); moveCell(e.shiftKey ? -1 : 1) }
          }}
          className="w-full bg-background border border-primary/50 rounded px-1 py-1 text-xs text-foreground focus:outline-none resize-none"
        />
      )
    }
    if (editingCell?.recordId === recordId && editingCell.column === column) {
      return (
        <input
          autoFocus
          value={cellDraft}
          onChange={(e) => setCellDraft(e.target.value)}
          onBlur={handleEditorBlur}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commitCellEdit()
            else if (e.key === 'Escape') { setEditingCell(null); setCellDraft('') }
            else if (e.key === 'Tab') { e.preventDefault(); moveCell(e.shiftKey ? -1 : 1) }
          }}
          className="h-6 w-full bg-background border border-primary/50 rounded px-1 text-xs text-foreground focus:outline-none"
        />
      )
    }
    // Status-style columns with NO lookup bound (a native `select` is plain
    // VARCHAR — it has no option source at all). Color them from a hash of the
    // value so a status column reads at a glance with zero configuration.
    if ((fieldType === 'select' || fieldType === 'multi_select') && value != null && value !== '') {
      const parts = String(value).split(',').map((s) => s.trim()).filter(Boolean)
      return (
        <span
          className={cn('flex flex-wrap items-center gap-1', isEditable && 'cursor-text hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
          title={isPendingCell ? `Unsaved · server value: ${rawValue == null ? '—' : String(rawValue)}` : undefined}
        >
          {parts.map((p) => <StatusChip key={p} value={p} />)}
        </span>
      )
    }
    // ── Text, drawn according to `display_style` (default `auto`) ──────────
    //
    // Everything above this point is driven by the DECLARED field type. This
    // last stretch also considers the value, because generated apps emit
    // `text` for almost everything — an Email column is rarely typed `email`.
    // `plain` skips all of it.
    const text = value == null ? '' : String(value)
    const style: DisplayStyle = (override.display_style as DisplayStyle) ?? 'auto'
    const cellCls = cn(
      'flex min-w-0 items-center gap-1.5',
      isEditable && 'cursor-text hover:bg-muted/30',
      isPendingCell && 'border-l-2 border-warning pl-1',
    )
    const pendingTitle = isPendingCell
      ? `Unsaved · server value: ${rawValue == null ? '—' : String(rawValue)}`
      : undefined

    if (text !== '' && style !== 'plain') {
      if (style === 'avatar') {
        return (
          <span className={cellCls} title={pendingTitle ?? text}>
            <InitialsAvatar name={text} />
            <span className="truncate font-medium text-foreground">{text}</span>
          </span>
        )
      }
      if (style === 'chip') {
        return (
          <span className={cn(cellCls, 'flex-wrap')} title={pendingTitle}>
            {text.split(',').map((s) => s.trim()).filter(Boolean)
              .map((p) => <StatusChip key={p} value={p} />)}
          </span>
        )
      }
      // `auto` and `link` both sniff; `link` just also applies to types that
      // auto would have left alone.
      const kind = sniffTextKind(text)
      if (kind) {
        return (
          <span className={cellCls} title={pendingTitle}>
            <TypedValue kind={kind} value={text} />
          </span>
        )
      }
      // A small repeating vocabulary reads far better as chips than as a
      // column of identical grey words. Inference is deliberately
      // conservative — see `looksLowCardinality`.
      if (style === 'auto' && autoChipColumns.has(column)) {
        return (
          <span className={cn(cellCls, 'flex-wrap')} title={pendingTitle}>
            <StatusChip value={text} />
          </span>
        )
      }
    }
    return (
      <span
        className={cn('block truncate', isEditable && 'cursor-text hover:bg-muted/30', isPendingCell && 'border-l-2 border-warning pl-1')}
        title={pendingTitle}
      >
        {text === '' ? <span className="text-muted-foreground/40">—</span> : text}
      </span>
    )
  }

  const hasActiveFilters = activeFilters.length > 0 || globalSearch.trim().length > 0 || !!sortCol || hiddenCols.size > 0

  // Total <td> count for full-width body rows (skeleton, empty state).
  const totalColumnCount = visibleColumns.length + (showSelectCol ? 1 : 0)
    + (showOpenCol ? 1 : 0) + (showRowActions ? 1 : 0)

  // Two distinct loading shapes, because they read very differently:
  //   - nothing on screen yet  → skeleton rows that reserve the layout
  //   - rows already on screen → dim them in place while the next page /
  //     filter / sort resolves, so the table doesn't blank and re-jump
  // Staged rows count as content: a grid holding only unsaved new rows is
  // showing the user their own work and must never be covered by skeletons.
  const showFirstLoadSkeleton = recordsFetching && displayRows.length === 0
  const dimWhileRefetching = recordsFetching && displayRows.length > 0

  // Drop every user-applied narrowing at once. Shared by the toolbar's Clear
  // chip and the empty state's call to action. Host-injected conditions
  // (`externalFilters`) deliberately survive — they belong to the dashboard
  // chart driving this grid, not to the user.
  const clearAllFilters = () => {
    if (!confirmGuard()) return
    setGlobalSearch('')
    setColFilters([])
    setSortCol(null)
    setHiddenCols(new Set())
    setPage(1)
  }

  // Grid-scoped hotkeys. Bound to the container rather than `window` so an
  // embedded grid inside a form only claims these keys while focus is
  // actually inside it — the host form keeps its own Ctrl+S otherwise.
  const handleGridKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!(e.ctrlKey || e.metaKey)) return
    const k = e.key.toLowerCase()
    if (k === 's') {
      // Deferred create has nothing of its own to commit — the host form owns
      // the save — so let the key bubble up to it untouched.
      if (deferCreate) return
      // preventDefault unconditionally: the browser's Save-page dialog is
      // never what someone pressing Ctrl+S over a grid wants, unsaved work
      // or not.
      e.preventDefault()
      e.stopPropagation()
      if (hasUnsaved) void commitAllPending()
      return
    }
    if (k === 'z') {
      // An open editor keeps its own native text undo — that's what Ctrl+Z
      // means while you're typing in a cell.
      if (editingCell || !undoEnabled || undoDepth === 0) return
      e.preventDefault()
      e.stopPropagation()
      undoLast()
    }
  }

  // ── Column totals ────────────────────────────────────────────────────────
  // Numeric columns can carry a footer aggregate. Every figure is computed
  // over `displayRows` — the page currently in memory plus any staged rows —
  // and never over the whole dataset, because the grid only ever holds one
  // page. The footer says so ("page") rather than leaving a partial number
  // to be misread as a grand total.
  const canAggregate = (field: FieldLite, override: ColumnOverride) =>
    NUMERIC_FIELD_TYPES.has(colTypeOf(field, override))
  // Opt-in per grid, and then only when there's something to total: no numeric
  // column visible → no footer at all, rather than an empty band. Turning the
  // band off doesn't forget which columns carry which aggregate — that's the
  // saved view's `col_aggs`, which this doesn't touch — so it comes back
  // unchanged if the author turns it on again.
  const showAggFooter = (grid?.show_totals_row ?? false)
    && visibleColumns.some(({ field, override }) => canAggregate(field, override))
  /** Styling for whichever footer cell carries the "page" scope caveat. */
  const aggScopeClass = 'border-t border-border text-center text-[10px] uppercase tracking-wider text-muted-foreground/60'

  /** Advance one column through none → sum → avg → count → none. */
  const cycleAgg = (fieldName: string) => {
    setColAggs((prev) => {
      const next = AGG_CYCLE[(AGG_CYCLE.indexOf(prev[fieldName] ?? null) + 1) % AGG_CYCLE.length]
      const out = { ...prev }
      if (next) out[fieldName] = next
      else delete out[fieldName]
      return out
    })
  }

  // What a total sees for one row: the pending edit when the cell has one, so
  // the figure tracks what's on screen rather than what's on the server.
  const aggCellValue = (dr: DisplayRow, column: string): unknown => {
    if (dr.kind === 'staged') return dr.staged.values[column]
    const p = pending[String(dr.record.id)]
    return p && column in p ? p[column] : (dr.record as Record<string, unknown>)[column]
  }

  const aggregateFor = (column: string, agg: ColumnAggregate, fieldType: string): string => {
    const filled = displayRows
      .map((dr) => aggCellValue(dr, column))
      .filter((v) => v != null && String(v).trim() !== '')
    // Count answers "how many rows have a value here", so it deliberately
    // counts unparseable entries too — that's what the user sees in the cell.
    if (agg === 'count') return String(filled.length)
    const nums = filled
      .map((v) => (typeof v === 'number' ? v : Number(String(v).replace(/[$%,\s]/g, ''))))
      .filter((n) => Number.isFinite(n))
    if (!nums.length) return '—'
    const sum = nums.reduce((a, b) => a + b, 0)
    const out = agg === 'avg' ? sum / nums.length : sum
    return fieldType === 'currency' ? formatCurrency(out)
      : fieldType === 'percent' ? formatPercent(out)
        : formatNumber(out)
  }

  // The grid this widget/route points at couldn't be loaded — most often it
  // was deleted and recreated, leaving a stale id in a published page widget.
  // Render a clear message instead of falling through to the editable grid,
  // where every save would throw "Cannot read properties of undefined
  // (reading 'table_id')" because `grid` is undefined.
  if (gridId && !gridLoading && !grid) {
    return (
      <div className="flex items-center justify-center h-full p-6 text-center">
        <div className="max-w-sm">
          <p className="text-sm font-medium text-foreground">This data grid is no longer available.</p>
          <p className="text-xs text-muted-foreground mt-1">
            It may have been deleted or recreated. Open this page in the builder, re-select the
            data grid for the widget, and republish the app.
          </p>
        </div>
      </div>
    )
  }

  return (
    <div className="flex flex-col h-full gap-3" onKeyDown={handleGridKeyDown}>
      {/* Header — split into a title block (back btn + grid name + badges)
          and an actions block (Add / Rules / Export / Import / Refresh /
          Configure). When `hideHeader` is set, the title block is hidden
          but the actions stay visible (right-aligned in their own row) so
          form attachments and "hide title bar" page widgets still let the
          user export/import/add/refresh. */}
      <div className="flex items-center gap-3">
        {!hideHeader && (
          <>
            {!embedded && (
              <button
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids`)}
                className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
              >
                <ArrowLeft className="h-4 w-4" />
              </button>
            )}
            <div className="min-w-0">
              <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
                <Grid3x3 className="h-5 w-5 text-muted-foreground shrink-0" />
                {editingName ? (
                  <>
                    <input
                      autoFocus
                      value={nameDraft}
                      onChange={(e) => setNameDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' && nameDraft.trim()) renameGridMutation.mutate(nameDraft.trim())
                        if (e.key === 'Escape') setEditingName(false)
                      }}
                      className="h-8 px-2 text-lg font-semibold rounded border border-border bg-surface text-foreground focus:outline-none focus:ring-1 focus:ring-primary min-w-[16rem]"
                    />
                    <button
                      onClick={() => nameDraft.trim() && renameGridMutation.mutate(nameDraft.trim())}
                      disabled={!nameDraft.trim() || renameGridMutation.isPending}
                      className="p-1 rounded text-success hover:bg-success/10 disabled:opacity-40"
                      title="Save (Enter)"
                    >
                      <Check className="h-4 w-4" />
                    </button>
                    <button
                      onClick={() => setEditingName(false)}
                      className="p-1 rounded text-muted-foreground hover:bg-muted/50"
                      title="Cancel (Esc)"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </>
                ) : (
                  <button
                    className="flex items-center gap-1.5 text-foreground hover:text-primary transition-colors group min-w-0"
                    onClick={() => { setNameDraft(grid?.name ?? ''); setEditingName(true) }}
                    title="Click to rename"
                  >
                    <span className="truncate">{grid?.name ?? 'Data Grid'}</span>
                    <Pencil className="h-3.5 w-3.5 opacity-0 group-hover:opacity-60 transition-opacity shrink-0" />
                  </button>
                )}
              </h1>
              {table && grid?.description && <p className="text-sm text-muted-foreground mt-0.5">{grid.description}</p>}
            </div>
            <Badge variant="secondary" className="ml-2">data grid</Badge>
            {activeView && <Badge variant="outline">view: {activeView.name}</Badge>}
          </>
        )}
        {/* Compact grid name on the actions row when the full title block
            is hidden — keeps the grid identifiable next to the buttons
            even with hideHeader on. Not editable in this compact form
            (rename still works via the standalone grid page). */}
        {hideHeader && grid?.name && (
          <span className="flex items-center gap-2 text-sm font-medium text-foreground min-w-0">
            <Grid3x3 className="h-4 w-4 text-muted-foreground shrink-0" />
            <span className="truncate">{grid.name}</span>
          </span>
        )}
        <div className="ml-auto flex items-center gap-2">
          {canCreate && (
            <button
              onClick={addRecordAndFocus}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 disabled:opacity-50 transition-colors"
              title="Add a record — fill it in, then save (server-side defaults + default-rule values apply on save)"
            >
              <Plus className="h-3.5 w-3.5" />
              Add record
            </button>
          )}
          {/* Rules + Configure are admin-only authoring actions — hidden
              when embedded inside a Page widget or the Published Portal so
              end users don't see (or click into) the schema-management
              surface. They remain visible on the standalone grid route. */}
          {!embedded && (
            <button
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/rules`)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
              title="Manage validation and default-value rules for this app — bind them to any column from the grid configurator"
            >
              <ShieldCheck className="h-3.5 w-3.5" />
              Rules
            </button>
          )}
          <button
            onClick={() => { setShowExport(true) }}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
          >
            <Download className="h-3.5 w-3.5" />
            Export
          </button>
          <button
            onClick={() => { setShowImport(true); setImportFile(null); setImportError(null); setImportResult(null); setImportUniqueFields(new Set()) }}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
          >
            <Upload className="h-3.5 w-3.5" />
            Import
          </button>
          <button
            onClick={() => refetchRecords()}
            disabled={recordsFetching}
            className="flex items-center justify-center h-8 w-8 rounded-md border border-border text-foreground hover:bg-muted/50 disabled:opacity-50 transition-colors"
            title="Refresh records"
          >
            <RefreshCw className={cn('h-3.5 w-3.5', recordsFetching && 'animate-spin')} />
          </button>
          {!embedded && (
            <button
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${gridId}/edit`)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
            >
              <Settings className="h-3.5 w-3.5" />
              Configure
            </button>
          )}
        </div>
      </div>

      {/* Toolbar */}
      <div className="flex items-center gap-1.5 flex-wrap shrink-0">
        {/* Global search */}
        <div className="relative flex-1 max-w-xs min-w-[160px]">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
          <input
            value={globalSearch}
            // Guarded: changing the search hides (and would drop) unsaved
            // rows/edits. Cancel swallows the keystroke (controlled input);
            // OK discards once, then typing flows freely.
            onChange={(e) => { if (!confirmGuard()) return; setGlobalSearch(e.target.value); setColFilters([]); setPage(1) }}
            placeholder="Search all columns…"
            className="h-8 w-full pl-8 pr-8 text-xs bg-surface border border-border rounded-md text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          />
          {globalSearch && (
            <button onClick={() => { if (!confirmGuard()) return; setGlobalSearch(''); setPage(1) }} className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Filter by column toggle */}
        <button
          type="button"
          onClick={() => setShowFilterRow((v) => !v)}
          title="Filter by column"
          className={cn(
            'flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border transition-colors',
            showFilterRow || activeFilters.length > 0
              ? 'border-primary/50 bg-primary/10 text-primary'
              : 'border-border bg-surface text-muted-foreground hover:text-foreground',
          )}
        >
          <Filter className="h-3.5 w-3.5" />
          Filter
          {activeFilters.length > 0 && (
            <span className="ml-0.5 text-[10px] font-semibold bg-warning/20 text-warning rounded px-1">
              {activeFilters.length}
            </span>
          )}
        </button>

        {/* Columns picker — toggle visibility + drag-to-reorder */}
        <ColumnsPicker
          fields={orderedFields}
          overrides={overrides}
          hidden={hiddenCols}
          onToggle={(name) => {
            setHiddenCols((prev) => {
              const next = new Set(prev)
              if (next.has(name)) next.delete(name)
              else next.add(name)
              return next
            })
          }}
          onReorder={(names) => setColOrder(names)}
        />

        {/* Undo — the keyboard binding needs a visible home, and the disabled
            state is the only place the cell-mode limitation is explained. */}
        {isEditable && (
          <button
            type="button"
            onClick={undoLast}
            disabled={!undoEnabled || undoDepth === 0}
            title={undoEnabled
              ? `Undo the last edit (Ctrl+Z)${undoDepth > 0 ? ` — ${undoDepth} step${undoDepth === 1 ? '' : 's'} available` : ''}`
              : 'Undo is unavailable in cell save mode — every edit saves the moment you make it'}
            className="flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground disabled:opacity-40 disabled:hover:text-muted-foreground transition-colors"
          >
            <Undo2 className="h-3.5 w-3.5" />
            Undo
          </button>
        )}

        <ShortcutHelp undoEnabled={undoEnabled} />

        {/* Saved view picker — bound to the RESOLVED active view so when
            the page loads with a grid/table default applied, the dropdown
            visually reflects which view is in play (instead of showing
            the placeholder while the default silently drives the grid).
            Picking the empty option clears the explicit choice, which
            falls back through grid.default_view_id → table.is_default. */}
        <select
          value={activeView?.id ?? ''}
          onChange={(e) => {
            if (!confirmGuard()) return
            const id = e.target.value || null
            setActiveViewId(id)
            setHydratedViewId(null)  // force re-hydration from the new view
            setPage(1)
          }}
          className="h-8 text-xs bg-surface border border-border rounded-md px-2 text-foreground"
        >
          <option value="">— None (fall back to default) —</option>
          {savedViews.map((sv) => (
            <option key={sv.id} value={sv.id}>
              {sv.name}{sv.is_default ? ' ★' : ''}
            </option>
          ))}
        </select>

        {activeView && (
          <button
            onClick={() => setDefaultViewMutation.mutate({ viewId: activeView.id, isDefault: !activeView.is_default })}
            title={activeView.is_default ? 'Remove as default' : 'Set as default for this table'}
            className={cn(
              'flex items-center justify-center h-8 w-8 rounded-md border transition-colors',
              activeView.is_default
                ? 'border-warning/50 bg-warning/10 text-warning'
                : 'border-border bg-surface text-muted-foreground hover:text-foreground',
            )}
          >
            <Star className={cn('h-3.5 w-3.5', activeView.is_default && 'fill-warning')} />
          </button>
        )}

        {/* Save current view */}
        <button
          onClick={() => { setSaveViewName(''); setSaveViewAsDefault(false); setShowSaveView(true) }}
          disabled={!hasActiveFilters && colOrder.length === 0}
          className="flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
        >
          <BookmarkCheck className="h-3.5 w-3.5" />
          Save view
        </button>

        {/* Sort chip */}
        {sortCol && (
          <div className="flex items-center gap-1 h-8 text-xs bg-primary/10 text-primary rounded-md px-2 border border-primary/20">
            {sortDir === 'asc' ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}
            {sortCol}
            <button onClick={() => { if (!confirmGuard()) return; setSortCol(null); setSortDir('asc') }} className="ml-0.5 hover:text-primary/60">
              <X className="h-3 w-3" />
            </button>
          </div>
        )}

        {/* One removable chip per condition — every filter is live now, so
            each needs its own way off. */}
        {activeFilters.map((f) => {
          // Host-injected conditions (a dashboard chart cross-filtering this
          // embedded grid) are locked: they carry a lock instead of a remove X,
          // because clearing them here would leave the host out of sync.
          // Drill-down conditions from `?filters=` are ordinary chips.
          const injected = externalFilters.some((e) => e.col === f.col && e.op === f.op)
          return (
            <div key={`${f.col}:${f.op}`} className={cn(
              'flex items-center gap-1 h-8 text-xs rounded-md px-2 border max-w-[200px]',
              injected
                ? 'bg-primary/10 text-primary border-primary/20'
                : 'bg-warning/10 text-warning border-warning/20',
            )}>
              <span className="truncate" title={describeFilter(f, labelForColumn(f.col))}>
                {describeFilter(f, labelForColumn(f.col))}
              </span>
              {injected ? (
                <Lock className="h-3 w-3 shrink-0" />
              ) : (
                <button
                  onClick={() => { if (!confirmGuard()) return; setColFilter(f.col, null); setPage(1) }}
                  className="ml-0.5 shrink-0"
                >
                  <X className="h-3 w-3" />
                </button>
              )}
            </div>
          )
        })}

        {hasActiveFilters && (
          <button
            onClick={clearAllFilters}
            className="flex items-center gap-1 h-8 px-2.5 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground"
          >
            <X className="h-3.5 w-3.5" />Clear
          </button>
        )}
      </div>

      {/* Save error banner — shown when a cell/row/batch save (or delete)
          was rejected by the backend. Most often this is a validation rule
          failure raised by ValidationError; the detail string is rendered
          verbatim so rule authors' error_message_template values come
          through. Dismissible — clears on next successful save too. */}
      {saveError && (
        <div className="flex items-start gap-2 px-3 py-2 rounded-md border border-destructive/40 bg-destructive/10 text-destructive text-xs whitespace-pre-wrap">
          <span className="font-medium shrink-0">Save failed:</span>
          <span className="flex-1">{saveError}</span>
          <button
            onClick={() => setSaveError(null)}
            className="shrink-0 p-0.5 rounded hover:bg-destructive/20"
            title="Dismiss"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      )}

      {/* Grid */}
      {/* DndContext wraps the <table>, not <thead>: it emits hidden
          accessibility <div>s as direct children, which are illegal inside
          <thead> (only <tr> is allowed) and trigger a hydration/nesting
          warning. SortableContext renders no DOM node, so it stays inside
          <thead> wrapping the header <tr>s. */}
      <div className={cn(
        'rounded-lg border border-border overflow-auto',
        // Size to content while there's little to show, so a one-row grid stops
        // leaving a pane of empty space under it. Past a screenful, go back to
        // stretch-and-scroll — behaviour for any real dataset is unchanged.
        records.length > 12 ? 'flex-1' : 'flex-initial min-h-0',
      )}>
        <DndContext sensors={headerSensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
        <table className="w-full text-xs">
          <thead className="bg-surface sticky top-0 z-10">
              <SortableContext items={visibleColumns.map((c) => c.field.name)} strategy={horizontalListSortingStrategy}>
                <tr>
                  {/* Open-record gutter (master-detail) — header is blank. */}
                  {showOpenCol && (
                    <th
                      // Measured to place every sticky cell behind it — see the
                      // `gutterW` layout effect.
                      ref={openColRef}
                      className={cn('w-10 border-b border-border', gutter.open, frozenCell(0, { header: true })?.className)}
                      style={frozenCell(0, { header: true })?.style}
                    />
                  )}
                  {/* Master select checkbox — toggles every visible row. */}
                  {showSelectCol && (
                    <th
                      ref={selectColRef}
                      className={cn('w-10 border-b border-border', gutter.select, frozenCell(selectColLeft, { header: true })?.className)}
                      style={frozenCell(selectColLeft, { header: true })?.style}
                    >
                      <input
                        type="checkbox"
                        checked={records.length > 0 && records.every((r) => selectedIds.has(r.id as string))}
                        ref={(el) => {
                          if (!el) return
                          const selectedOnPage = records.filter((r) => selectedIds.has(r.id as string)).length
                          el.indeterminate = selectedOnPage > 0 && selectedOnPage < records.length
                        }}
                        onChange={(e) => {
                          const next = new Set(selectedIds)
                          if (e.target.checked) records.forEach((r) => next.add(r.id as string))
                          else records.forEach((r) => next.delete(r.id as string))
                          setSelectedIds(next)
                        }}
                        className="h-3.5 w-3.5 rounded accent-primary cursor-pointer"
                        title="Select all on this page"
                      />
                    </th>
                  )}
                  {visibleColumns.map(({ field, override }, colIdx) => (
                    <SortableHeaderCell
                      key={field.id}
                      field={field}
                      override={override}
                      frozenLeft={freezeFirstCol && colIdx === 0 ? firstColLeft : undefined}
                      sortDir={sortCol === field.name ? sortDir : null}
                      onSort={() => toggleSort(field.name)}
                      width={widthFor(field.name)}
                      onResize={(next) => setColWidths((prev) => ({ ...prev, [field.name]: next }))}
                      onAutoFit={() => setColWidths((prev) => {
                        const next = { ...prev }
                        delete next[field.name]
                        return next
                      })}
                    />
                  ))}
                  {/* Row-actions gutter — header is blank, the buttons are
                      hover-revealed per row. */}
                  {showRowActions && <th className="w-16 border-b border-border bg-surface" />}
                </tr>
                {showFilterRow && (
                  <tr>
                    {showOpenCol && (
                      <th
                        className={cn('border-b border-border', gutter.open, frozenCell(0, { header: true })?.className)}
                        style={frozenCell(0, { header: true })?.style}
                      />
                    )}
                    {showSelectCol && (
                      <th
                        className={cn('border-b border-border', gutter.select, frozenCell(selectColLeft, { header: true })?.className)}
                        style={frozenCell(selectColLeft, { header: true })?.style}
                      />
                    )}
                    {visibleColumns.map(({ field, override }, colIdx) => {
                      const fieldType = (override.field_type_override as string) || field.field_type
                      // Only a `lookup`-typed field binds an option source, and
                      // it stores the lookup id in `formula`; a grid override
                      // can point any column at one explicitly.
                      const lookupId = override.lookup_id
                        ?? (field.field_type === 'lookup' ? field.formula : null)
                      return (
                        <th
                          key={field.id}
                          className={cn(
                            'px-2 pb-2 border-b border-border bg-surface',
                            freezeFirstCol && colIdx === 0 && 'sticky border-r shadow-[2px_0_4px_-2px_rgba(0,0,0,0.15)]',
                          )}
                          style={(() => {
                            const w = widthFor(field.name)
                            return {
                              ...(w ? { width: w, minWidth: w, maxWidth: w } : {}),
                              ...(freezeFirstCol && colIdx === 0 ? { left: firstColLeft, zIndex: 3 } : {}),
                            }
                          })()}
                        >
                          <ColumnFilterControl
                            column={field.name}
                            fieldType={fieldType}
                            label={resolveColumnLabel(field, override)}
                            lookupId={lookupId}
                            distinctValues={lookupId ? undefined : distinctValuesFor(field.name)}
                            value={colFilters.find((f) => f.col === field.name) ?? null}
                            onChange={(next) => {
                              if (!confirmGuard()) return
                              setColFilter(field.name, next)
                              setGlobalSearch('')
                              setPage(1)
                            }}
                          />
                        </th>
                      )
                    })}
                    {showRowActions && <th className="w-16 border-b border-border bg-surface" />}
                  </tr>
                )}
              </SortableContext>
          </thead>
          <tbody
            className={cn(
              'transition-opacity',
              // Pointer events off too: clicking a row that's about to be
              // replaced by the incoming page would select a stale record.
              dimWhileRefetching && 'opacity-60 pointer-events-none',
            )}
          >
            {displayRows.map((dr, rowIdx) => {
              // ── Staged (unsaved new) row ──────────────────────────────────
              if (dr.kind === 'staged') {
                const s = dr.staged
                const rid = s.tempId
                // Synthetic record — one uniform row shape for renderCell.
                const sRec: Record<string, unknown> = { id: rid, ...s.values }
                const hasRowError = !!rowErrors[rid]
                return (
                  <tr
                    key={rid}
                    className={cn(
                      'group',
                      hasRowError
                        ? 'ring-1 ring-inset ring-destructive/60 bg-destructive/5'
                        : 'ring-1 ring-inset ring-primary/40 bg-primary/5',
                      s.saving && 'opacity-60',
                    )}
                    title={hasRowError ? rowErrors[rid] : 'Unsaved new record'}
                    onClick={() => isEditable && setActiveRowId(rid)}
                  >
                    {/* A staged row has no saved record to open yet. */}
                    {showOpenCol && (
                      <td
                        className={cn('border-b border-border/40', gutter.open, frozenCell(0)?.className)}
                        style={frozenCell(0)?.style}
                      />
                    )}
                    {showSelectCol && (
                      <td
                        className={cn('border-b border-border/40', gutter.select, frozenCell(selectColLeft)?.className)}
                        style={frozenCell(selectColLeft)?.style}
                      >
                        {/* Staged rows can't be bulk-selected (no id to act on
                            yet) — the slot shows the "new" badge instead. */}
                        <span className="inline-block text-[9px] font-semibold uppercase tracking-wider text-primary bg-primary/15 rounded px-1" title="Unsaved new record">
                          new
                        </span>
                      </td>
                    )}
                    {visibleColumns.map(({ field, override }, colIdx) => {
                      const w = widthFor(field.name)
                      const isSelected = selectedCell?.recordId === rid && selectedCell.column === field.name
                      const isEditingThis = editingCell?.recordId === rid && editingCell.column === field.name
                      const cellError = s.errors?.[field.name]
                      const frozen = colIdx === 0 ? frozenCell(firstColLeft, { divider: true }) : null
                      return (
                        <td
                          key={field.id}
                          ref={isSelected ? selectedTdRef : undefined}
                          tabIndex={isSelected ? 0 : -1}
                          onClick={(e) => selectCell(rid, field.name, e.shiftKey)}
                          onDoubleClick={() => {
                            const ft = (override.field_type_override as string) || field.field_type
                            const kind = editorKindFor(field, override)
                            if (isCellEditable(field.name, override, ft) && (kind === 'inline' || kind === 'picker')) {
                              beginEdit(rid, field.name)
                            }
                          }}
                          onKeyDown={(e) => handleCellKeyDown(e, rid, field, override)}
                          className={cn(
                            'px-3 py-2 border-b border-border/40 align-top focus:outline-none',
                            frozen?.className,
                            // Range members tint; only the focused cell rings.
                            // The frozen column must stay opaque or the
                            // scrolling columns show through it, so its tint
                            // goes on as a flat gradient over `bg-card`
                            // instead of a translucent background colour.
                            inSelectedRange(rowIdx, colIdx) && (frozen
                              ? 'bg-gradient-to-r from-primary/10 to-primary/10'
                              : 'bg-primary/10'),
                            isSelected && !isEditingThis && 'ring-2 ring-inset ring-primary/70',
                            cellError && !isSelected && 'ring-1 ring-inset ring-destructive',
                          )}
                          style={{
                            ...(w ? { width: w, minWidth: w, maxWidth: w } : {}),
                            ...(frozen?.style ?? {}),
                          }}
                          title={cellError}
                        >
                          {renderCell(sRec, field.name, override, (override.field_type_override as string) || field.field_type, field.related_table_id, field.attachment_storage, field.field_type === 'lookup' ? (field.formula ?? null) : null)}
                        </td>
                      )
                    })}
                    {showRowActions && (
                      <td className="w-16 border-b border-border/40 text-center">
                        {/* A staged row has nothing on the server to duplicate
                            or delete — the one useful action is dropping it. */}
                        <button
                          type="button"
                          onClick={(e) => { e.stopPropagation(); discardStagedRow(rid) }}
                          className="p-1 rounded text-muted-foreground/40 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-destructive hover:bg-destructive/10 transition-all"
                          title="Discard this unsaved row"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </td>
                    )}
                  </tr>
                )
              }
              // ── Fetched record / pinned overlay row ───────────────────────
              const r = dr.record
              const rid = String(r.id)
              const isSel = selectedIds.has(rid)
              const hasPending = !!pending[rid] && Object.keys(pending[rid]).length > 0
              const hasRowError = !!rowErrors[rid]
              return (
              <tr
                key={rid}
                className={cn(
                  'group hover:bg-surface/40',
                  isSel && 'bg-primary/5',
                  hasRowError ? 'ring-1 ring-inset ring-destructive/60 bg-destructive/5' : hasPending && 'ring-1 ring-inset ring-warning/40',
                )}
                title={hasRowError ? rowErrors[rid] : undefined}
                onClick={() => isEditable && setActiveRowId(rid)}
              >
                {showOpenCol && (
                  <td
                    className={cn('border-b border-border/40', gutter.open, frozenCell(0)?.className)}
                    style={frozenCell(0)?.style}
                  >
                    <button
                      type="button"
                      // stopPropagation so opening the record doesn't also make
                      // this the active (edit-target) row behind the navigation.
                      onClick={(e) => { e.stopPropagation(); onOpenRecord?.(rid) }}
                      className="text-muted-foreground/40 hover:text-primary"
                      title="Open record"
                    >
                      <ExternalLink className="h-3.5 w-3.5" />
                    </button>
                  </td>
                )}
                {showSelectCol && (
                  <td
                    className={cn('border-b border-border/40', gutter.select, frozenCell(selectColLeft)?.className)}
                    style={frozenCell(selectColLeft)?.style}
                  >
                    <input
                      type="checkbox"
                      checked={isSel}
                      onChange={(e) => {
                        const next = new Set(selectedIds)
                        if (e.target.checked) next.add(rid)
                        else next.delete(rid)
                        setSelectedIds(next)
                      }}
                      className="h-3.5 w-3.5 rounded accent-primary cursor-pointer"
                    />
                  </td>
                )}
                {visibleColumns.map(({ field, override }, colIdx) => {
                  const w = widthFor(field.name)
                  const isSelected = selectedCell?.recordId === rid && selectedCell.column === field.name
                  const isEditingThis = editingCell?.recordId === rid && editingCell.column === field.name
                  const frozen = colIdx === 0 ? frozenCell(firstColLeft, { divider: true }) : null
                  return (
                  <td
                    key={field.id}
                    ref={isSelected ? selectedTdRef : undefined}
                    // Select-then-edit: single click selects (ring + Ctrl+C
                    // copies), dblclick / Enter / F2 / typing edits. The td is
                    // focusable while selected so it receives keyboard events.
                    tabIndex={isSelected ? 0 : -1}
                    onClick={(e) => selectCell(rid, field.name, e.shiftKey)}
                    onDoubleClick={() => {
                      const ft = (override.field_type_override as string) || field.field_type
                      const kind = editorKindFor(field, override)
                      if (isCellEditable(field.name, override, ft) && (kind === 'inline' || kind === 'picker')) {
                        beginEdit(rid, field.name)
                      }
                    }}
                    onKeyDown={(e) => handleCellKeyDown(e, rid, field, override)}
                    className={cn(
                      'px-3 py-2 border-b border-border/40 align-top focus:outline-none',
                      frozen?.className,
                      // See the staged-row cell above for why the frozen
                      // column tints with a flat gradient, not a background.
                      inSelectedRange(rowIdx, colIdx) && (frozen
                        ? 'bg-gradient-to-r from-primary/10 to-primary/10'
                        : 'bg-primary/10'),
                      isSelected && !isEditingThis && 'ring-2 ring-inset ring-primary/70',
                    )}
                    style={{
                      ...(w ? { width: w, minWidth: w, maxWidth: w } : {}),
                      ...(frozen?.style ?? {}),
                    }}
                  >
                    {renderCell(r, field.name, override, (override.field_type_override as string) || field.field_type, field.related_table_id, field.attachment_storage, field.field_type === 'lookup' ? (field.formula ?? null) : null)}
                  </td>
                )})}
                {showRowActions && (
                  <td className="w-16 border-b border-border/40 whitespace-nowrap text-center">
                    {/* Hover-revealed, but `focus:opacity-100` keeps them
                        reachable by keyboard — an invisible tab stop that
                        never appears is worse than no button at all. */}
                    {canCreate && (
                      <button
                        type="button"
                        onClick={(e) => { e.stopPropagation(); duplicateRecord(r) }}
                        className="p-1 rounded text-muted-foreground/40 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-primary hover:bg-primary/10 transition-all"
                        title="Duplicate — stages an unsaved copy below this row"
                      >
                        <Copy className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {canDelete && (
                      <button
                        type="button"
                        // Routed through bulkDeleteMutation, not a bare
                        // tablesApi.deleteRecord: that mutation is the only
                        // delete path wired to the offline outbox, and the
                        // old per-row trash button was removed precisely
                        // because it bypassed it.
                        onClick={(e) => {
                          e.stopPropagation()
                          if (confirm('Delete this record? This cannot be undone.')) {
                            bulkDeleteMutation.mutate([rid])
                          }
                        }}
                        disabled={bulkDeleteMutation.isPending}
                        className="p-1 rounded text-muted-foreground/40 opacity-0 group-hover:opacity-100 focus:opacity-100 hover:text-destructive hover:bg-destructive/10 disabled:opacity-20 transition-all"
                        title="Delete this record"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </td>
                )}
              </tr>
            )})}
            {/* First load: shaped placeholders, not an empty-state message.
                `records` is [] until the fetch resolves, so without this the
                body fell through to "No records match…" — telling the user
                their filters were wrong while the data was still in flight. */}
            {displayRows.length === 0 && showFirstLoadSkeleton && (
              <SkeletonRows rows={Math.min(pageSize, 8)} cols={totalColumnCount} />
            )}
            {displayRows.length === 0 && !showFirstLoadSkeleton && (
              <tr>
                <td colSpan={totalColumnCount} className="p-0">
                  {hasActiveFilters ? (
                    <EmptyState
                      icon={Filter}
                      title="No records match"
                      description="No record satisfies the search and filters currently applied."
                      action={{ label: 'Clear filters', onClick: clearAllFilters }}
                      className="py-10"
                    />
                  ) : (
                    <EmptyState
                      icon={Grid3x3}
                      title="No records yet"
                      description={canCreate
                        ? 'Add the first record to start filling in this grid.'
                        : 'This table has no records yet.'}
                      action={canCreate ? { label: 'Add record', onClick: addRecordAndFocus } : undefined}
                      className="py-10"
                    />
                  )}
                </td>
              </tr>
            )}
          </tbody>
          {/* Totals band. Sticky to the bottom of the scroll container so it
              stays readable on a long page, mirroring the sticky <thead>.
              Every numeric column is clickable even when it shows nothing —
              that's the only way to turn an aggregate on. */}
          {showAggFooter && displayRows.length > 0 && (
            <tfoot className="sticky bottom-0 z-[2]">
              <tr className="bg-surface">
                {/* The scope caveat lives in the leading gutter when there is
                    one — it reads as a row label for the whole band. With no
                    gutters it moves to the trailing actions cell; with neither
                    (a read-only embedded grid with no row actions) the
                    per-cell tooltips carry it. */}
                {showOpenCol && (() => {
                  const g = frozenCell(0, { header: true })
                  return <td className={cn(g?.className, aggScopeClass)} style={g?.style}>page</td>
                })()}
                {showSelectCol && (() => {
                  const g = frozenCell(selectColLeft, { header: true })
                  return (
                    <td className={cn(g?.className, aggScopeClass)} style={g?.style}>
                      {showOpenCol ? null : 'page'}
                    </td>
                  )
                })()}
                {visibleColumns.map(({ field, override }, colIdx) => {
                  const w = widthFor(field.name)
                  const frozen = colIdx === 0 ? frozenCell(firstColLeft, { divider: true, header: true }) : null
                  const agg = colAggs[field.name]
                  const aggregatable = canAggregate(field, override)
                  return (
                    <td
                      key={field.id}
                      className={cn(
                        'px-3 py-1.5 border-t border-border text-right text-xs tabular-nums',
                        frozen?.className,
                      )}
                      style={{
                        ...(w ? { width: w, minWidth: w, maxWidth: w } : {}),
                        ...(frozen?.style ?? {}),
                      }}
                    >
                      {aggregatable ? (
                        <button
                          type="button"
                          onClick={() => cycleAgg(field.name)}
                          className={cn(
                            'w-full text-right rounded px-1 py-0.5 hover:bg-muted/50 transition-all',
                            // An unset column shows a faint Σ that firms up on
                            // hover/focus — visible enough to be found, quiet
                            // enough not to read as data.
                            agg ? 'text-foreground' : 'text-muted-foreground/30 hover:text-foreground focus:text-foreground',
                          )}
                          title={agg
                            ? `${AGG_LABEL[agg]} of this page — click to change`
                            : 'Show a total for this column'}
                        >
                          {agg ? (
                            <>
                              <span className="text-[10px] uppercase tracking-wider text-muted-foreground mr-1.5">
                                {AGG_LABEL[agg]}
                              </span>
                              {aggregateFor(field.name, agg, colTypeOf(field, override))}
                            </>
                          ) : (
                            <Sigma className="h-3 w-3 inline-block" />
                          )}
                        </button>
                      ) : null}
                    </td>
                  )
                })}
                {showRowActions && (
                  <td className={cn('w-16', aggScopeClass)}>
                    {showOpenCol || showSelectCol ? null : 'page'}
                  </td>
                )}
              </tr>
            </tfoot>
          )}
        </table>
        </DndContext>
      </div>

      {/* Save-mode bar — surfaces pending row/batch edits and staged new
          rows with explicit commit + discard controls. In cell mode edits
          commit immediately, so it only appears while new rows are staged. */}
      {isEditable && ((saveMode !== 'cell' && pendingCount > 0) || stagedRows.length > 0) && (
        <div className="flex items-center gap-3 px-3 py-2 rounded-md border border-warning/40 bg-warning/10 text-xs shrink-0">
          <span className="text-foreground font-medium">
            {deferCreate
              // The grid can't commit these on its own — there's no parent
              // record to attach them to yet — so say where Save actually is.
              ? `${stagedRows.length} new record${stagedRows.length === 1 ? '' : 's'} — saved with the form`
              : [
                pendingCount > 0
                  ? `${pendingCount} unsaved change${pendingCount === 1 ? '' : 's'}${saveMode === 'batch' && pendingRowCount > 1 ? ` across ${pendingRowCount} rows` : ''}`
                  : null,
                stagedRows.length > 0
                  ? `${stagedRows.length} new record${stagedRows.length === 1 ? '' : 's'}`
                  : null,
              ].filter(Boolean).join(' · ')}
          </span>
          {/* Save all also appears outside batch mode while new rows are
              staged — with no per-row save control, this is the explicit way
              to commit them (row exit commits too in cell/row modes). */}
          {!deferCreate && (saveMode === 'batch' || stagedRows.length > 0) && (
            <button
              onClick={commitAllPending}
              className="flex items-center gap-1.5 px-3 py-1 rounded bg-primary text-primary-foreground font-medium hover:bg-primary/90 transition-colors"
            >
              <Save className="h-3.5 w-3.5" />
              Save all
            </button>
          )}
          {saveMode === 'row' && activeRowId && pending[activeRowId] && (
            <button
              onClick={() => commitPendingForRecord(activeRowId)}
              className="flex items-center gap-1.5 px-3 py-1 rounded bg-primary text-primary-foreground font-medium hover:bg-primary/90 transition-colors"
            >
              <Save className="h-3.5 w-3.5" />
              Save row
            </button>
          )}
          <button
            onClick={discardAllPending}
            className="text-muted-foreground hover:text-foreground transition-colors ml-auto"
          >
            Discard {saveMode === 'batch' ? 'all' : ''}
          </button>
        </div>
      )}

      {/* Bulk-action bar — slides in when any row is selected. Lives above
          the pagination footer so the count stays anchored to the bottom. */}
      {showSelectCol && selectedIds.size > 0 && (
        <div className="flex items-center gap-3 px-3 py-2 rounded-md border border-primary/30 bg-primary/10 text-xs shrink-0">
          <span className="text-foreground font-medium">
            {selectedIds.size} record{selectedIds.size === 1 ? '' : 's'} selected
          </span>
          {canCreate && (
            <button
              onClick={duplicateSelected}
              className="flex items-center gap-1.5 px-3 py-1 rounded bg-primary text-primary-foreground font-medium hover:bg-primary/90 transition-colors"
              title="Stage an unsaved copy directly under each selected record"
            >
              <Copy className="h-3.5 w-3.5" />
              Duplicate {selectedIds.size}
            </button>
          )}
          {canDelete && (
            <button
              onClick={() => {
                if (confirm(`Delete ${selectedIds.size} record${selectedIds.size === 1 ? '' : 's'}? This cannot be undone.`)) {
                  bulkDeleteMutation.mutate([...selectedIds])
                }
              }}
              disabled={bulkDeleteMutation.isPending}
              className="flex items-center gap-1.5 px-3 py-1 rounded bg-destructive text-destructive-foreground font-medium hover:bg-destructive/90 disabled:opacity-50 transition-colors"
            >
              <Trash2 className="h-3.5 w-3.5" />
              {bulkDeleteMutation.isPending ? 'Deleting…' : `Delete ${selectedIds.size}`}
            </button>
          )}
          <button
            onClick={() => setSelectedIds(new Set())}
            className="text-muted-foreground hover:text-foreground transition-colors ml-auto"
          >
            Clear selection
          </button>
        </div>
      )}

      {/* Pagination — always visible. Shows record range, page-size picker,
          first/prev/next/last controls, and a page indicator. */}
      <div className="flex items-center justify-between gap-3 mt-2 text-xs text-muted-foreground shrink-0">
        <div className="flex items-center gap-2">
          <span>
            {total === 0
              ? 'No records'
              : `${(page - 1) * pageSize + 1}–${Math.min(page * pageSize, total)} of ${total.toLocaleString()}`}
          </span>
          <span className="text-muted-foreground/40">·</span>
          <label className="flex items-center gap-1.5">
            <span>Rows per page</span>
            <select
              value={pageSize}
              onChange={(e) => { if (!confirmGuard()) return; setPageSize(Number(e.target.value)); setPage(1) }}
              className="h-7 text-xs bg-background border border-border rounded-md px-1.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer"
            >
              {[25, 50, 100, 200].map((n) => (
                <option key={n} value={n}>{n}</option>
              ))}
            </select>
          </label>
        </div>
        <div className="flex items-center gap-1">
          <button
            onClick={() => changePage(1)}
            disabled={page === 1}
            className="h-7 w-7 flex items-center justify-center rounded-md border border-border bg-surface text-foreground disabled:opacity-40 hover:bg-muted/50 transition-colors"
            title="First page"
          >
            <ChevronsLeft className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => changePage(Math.max(1, page - 1))}
            disabled={page === 1}
            className="h-7 w-7 flex items-center justify-center rounded-md border border-border bg-surface text-foreground disabled:opacity-40 hover:bg-muted/50 transition-colors"
            title="Previous page"
          >
            <ChevronLeft className="h-3.5 w-3.5" />
          </button>
          <span className="px-2 text-foreground">
            Page {page} of {Math.max(1, Math.ceil(total / pageSize))}
          </span>
          <button
            onClick={() => changePage(page + 1)}
            disabled={page * pageSize >= total}
            className="h-7 w-7 flex items-center justify-center rounded-md border border-border bg-surface text-foreground disabled:opacity-40 hover:bg-muted/50 transition-colors"
            title="Next page"
          >
            <ChevronRight className="h-3.5 w-3.5" />
          </button>
          <button
            onClick={() => changePage(Math.max(1, Math.ceil(total / pageSize)))}
            disabled={page * pageSize >= total}
            className="h-7 w-7 flex items-center justify-center rounded-md border border-border bg-surface text-foreground disabled:opacity-40 hover:bg-muted/50 transition-colors"
            title="Last page"
          >
            <ChevronsRight className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Save view modal */}
      <Modal open={showSaveView} onClose={() => setShowSaveView(false)} title="Save current state as view" size="sm">
        <div className="space-y-3">
          <Input
            label="View name"
            value={saveViewName}
            onChange={(e) => setSaveViewName(e.target.value)}
            placeholder="e.g. Active orders by priority"
            autoFocus
          />
          <label className="flex items-center gap-2 text-sm text-foreground cursor-pointer">
            <input
              type="checkbox"
              checked={saveViewAsDefault}
              onChange={(e) => setSaveViewAsDefault(e.target.checked)}
              className="h-4 w-4 rounded"
            />
            <span>Set as default for this table</span>
          </label>
          <p className="text-[11px] text-muted-foreground">
            Captures the current filters, sort, and column order. Anyone opening this grid (or the underlying table) will see this view first if marked default.
          </p>
          <div className="flex justify-end gap-2 pt-2 border-t border-border">
            <Button variant="outline" onClick={() => setShowSaveView(false)}>Cancel</Button>
            <Button
              disabled={!saveViewName.trim() || createViewMutation.isPending}
              onClick={() => createViewMutation.mutate({ name: saveViewName.trim(), is_default: saveViewAsDefault })}
              isLoading={createViewMutation.isPending}
            >
              <Save className="h-3.5 w-3.5" />
              Save view
            </Button>
          </div>
        </div>
      </Modal>

      {/* Export modal — choose CSV or Excel */}
      <Modal open={showExport} onClose={() => setShowExport(false)} title="Export Data Grid" size="sm">
        <div className="space-y-3">
          <p className="text-sm text-muted-foreground">
            Download every record in this grid. Both formats export only the visible columns; CSV additionally applies your configured display labels.
          </p>
          <div className="grid grid-cols-2 gap-2">
            <button
              onClick={() => exportCsvMutation.mutate()}
              disabled={exportCsvMutation.isPending}
              className="flex flex-col items-center gap-1 p-4 rounded-md border border-border hover:border-primary/50 hover:bg-surface/50 transition-colors disabled:opacity-50"
            >
              <FileText className="h-6 w-6 text-info" />
              <span className="text-sm font-medium">CSV</span>
              <span className="text-[10px] text-muted-foreground text-center">
                Visible columns · display labels · {visibleColumns.length} cols
              </span>
            </button>
            <button
              onClick={() => exportExcelMutation.mutate()}
              disabled={exportExcelMutation.isPending}
              className="flex flex-col items-center gap-1 p-4 rounded-md border border-border hover:border-success/50 hover:bg-surface/50 transition-colors disabled:opacity-50"
            >
              <FileText className="h-6 w-6 text-success" />
              <span className="text-sm font-medium">Excel</span>
              <span className="text-[10px] text-muted-foreground text-center">
                Visible columns · {visibleColumns.length} cols · all rows
              </span>
            </button>
          </div>
          {(exportCsvMutation.isPending || exportExcelMutation.isPending) && (
            <p className="text-xs text-muted-foreground italic">Preparing download…</p>
          )}
          <div className="flex justify-end pt-2 border-t border-border">
            <Button variant="outline" onClick={() => setShowExport(false)}>Close</Button>
          </div>
        </div>
      </Modal>

      {/* Import modal — accepts .csv, .xlsx, .xls. Format is detected from extension. */}
      <Modal open={showImport} onClose={() => setShowImport(false)} title="Import into Data Grid" size="md">
        <div className="space-y-3">
          <p className="text-sm text-muted-foreground">
            Upload a CSV or Excel file. Header row must match this table's column names exactly. Columns not in the table are ignored; system fields and read-only columns are skipped.
          </p>
          <div>
            <label className="text-xs font-medium text-foreground block mb-1">File</label>
            <input
              type="file"
              accept=".csv,.xlsx,.xls"
              onChange={handleImportFileChange}
              className="w-full text-xs text-foreground file:mr-2 file:py-1.5 file:px-3 file:rounded file:border file:border-border file:bg-surface file:text-foreground file:cursor-pointer"
            />
            {importFile && (
              <p className="text-[11px] text-muted-foreground mt-1">
                {importFile.name} · {(importFile.size / 1024).toFixed(1)} KB ·
                {' '}{importFile.name.toLowerCase().endsWith('.csv') ? 'CSV import' : 'Excel import'}
              </p>
            )}
          </div>

          <div>
            <p className="text-xs font-medium text-foreground mb-1">Upsert by (optional)</p>
            <p className="text-[11px] text-muted-foreground mb-2">
              Pick columns whose values uniquely identify a row. Matching rows in the file are <span className="font-medium">updated</span> instead of inserted as new records. Leave empty to insert everything.
            </p>
            <div className="max-h-40 overflow-y-auto rounded border border-border p-2 grid grid-cols-2 gap-1">
              {importableFields.map((f) => (
                <label key={f.id} className="flex items-center gap-1.5 text-xs cursor-pointer hover:bg-muted/30 px-1 rounded">
                  <input
                    type="checkbox"
                    checked={importUniqueFields.has(f.name)}
                    onChange={(e) => {
                      const next = new Set(importUniqueFields)
                      if (e.target.checked) next.add(f.name)
                      else next.delete(f.name)
                      setImportUniqueFields(next)
                    }}
                    className="h-3.5 w-3.5 rounded"
                  />
                  <span className="truncate">{f.label || f.name}</span>
                </label>
              ))}
            </div>
          </div>

          {importError && (
            <div className="rounded-md border border-destructive/40 bg-destructive/5 p-2 text-xs text-destructive flex items-start gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 mt-0.5 shrink-0" />
              <span>{importError}</span>
            </div>
          )}

          {importResult && (
            <div className="rounded-md border border-success/40 bg-success/5 p-2 text-xs text-success flex items-start gap-1.5">
              <CheckCircle2 className="h-3.5 w-3.5 mt-0.5 shrink-0" />
              <span>
                Imported · created {importResult.created}, updated {importResult.updated}.
              </span>
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2 border-t border-border">
            <Button variant="outline" onClick={() => setShowImport(false)}>
              {importResult ? 'Close' : 'Cancel'}
            </Button>
            {!importResult && (
              <Button
                disabled={!importFile || importMutation.isPending}
                onClick={() => importMutation.mutate()}
                isLoading={importMutation.isPending}
              >
                <Upload className="h-3.5 w-3.5" />
                Import
              </Button>
            )}
          </div>
        </div>
      </Modal>

      {/* Linked-form popup. Wait for the form definition so we know its table.
          Cross-table form (master-detail): render against the form's OWN table
          in create mode; same-table form: edit the grid row as before. */}
      {formPopup && grid && orgId && appId && linkedForm && (() => {
        const crossTable = formCrossTable
        // Cross-table with a matched record → open it in edit mode, showing its
        // current values at the top of the popup (boxes stay empty; typing a
        // value updates that field on the matched record). (PITAI-306)
        const matched = crossTable ? formMatchedRecord : null
        return (
        <FormPopupModal
          onClose={() => setFormPopup(null)}
          formId={formPopup.formId}
          recordId={matched ? (matched.id as string) : (crossTable ? null : formPopup.recordId)}
          orgId={orgId}
          appId={appId}
          tableId={crossTable ? linkedForm.table_id : grid.table_id}
          currentValues={matched ?? undefined}
          onSuccess={(savedByColumn) => {
            // Form→grid mapping (PITAI-306): copy mapped form values into the
            // grid row's columns, then refresh.
            const map = formPopup.column ? overrides[formPopup.column]?.form_field_map : undefined
            if (map?.length && formPopup.recordId && savedByColumn) {
              const patch: Record<string, unknown> = {}
              for (const m of map) {
                if (m.source && m.target && savedByColumn[m.source] !== undefined) {
                  patch[m.target] = savedByColumn[m.source]
                }
              }
              if (Object.keys(patch).length > 0) {
                updateCellMutation.mutate({ recordId: formPopup.recordId, data: patch })
              }
            }
            setFormPopup(null)
            qc.invalidateQueries({ queryKey: ['data-grid-records', gridId] })
          }}
        />
        )
      })()}
    </div>
  )
}

// Resolves and displays a lookup column's value for an auto-fill target cell
// (PITAI). Given the row's lookup selection (`lookupValue`), it finds the
// matching option and shows the requested `source` column — so a mapped grid
// column displays the lookup-derived value without anything being stored.
function LookupDerivedValue({ lookupId, source, lookupValue }: { lookupId: string; source: string; lookupValue: unknown }) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const strVal = lookupValue == null ? '' : String(lookupValue)
  const opt = options.find((o) => o.value === strVal)
  const v = !opt
    ? undefined
    : source === 'value' ? opt.value : source === 'label' ? opt.label : (opt.extras ?? {})[source]
  return v == null || v === ''
    ? <span className="text-muted-foreground/40 italic text-xs">—</span>
    : <>{String(v)}</>
}

// ── Keyboard shortcut reference ───────────────────────────────────────────
// The grid's keyboard support isn't discoverable from anywhere else, which is
// most of why it reads as absent. This popover is the only place it's
// written down.

function ShortcutHelp({ undoEnabled }: { undoEnabled: boolean }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [open])

  const groups: { title: string; items: [string, string][] }[] = [
    {
      title: 'Move',
      items: [
        ['↑ ↓ ← →', 'Move the selection'],
        ['Shift + arrows', 'Extend the selection'],
        ['Shift + click', 'Extend to the clicked cell'],
        ['Tab / Shift + Tab', 'Next / previous editable cell'],
        ['Ctrl + A', 'Select every cell on this page'],
        ['Esc', 'Collapse the range, then clear it'],
      ],
    },
    {
      title: 'Edit',
      items: [
        ['Enter / F2', 'Edit the selected cell'],
        ['Any character', 'Replace the cell and start typing'],
        ['Esc while editing', 'Cancel the edit'],
      ],
    },
    {
      title: 'Blocks',
      items: [
        ['Ctrl + C', 'Copy the cell or range as TSV'],
        ['Ctrl + V', 'Paste a block, anchored top-left of the selection'],
        ['Ctrl + D', 'Fill the selection’s top row downward'],
      ],
    },
    {
      title: 'Save',
      items: [
        ['Ctrl + S', 'Save everything pending'],
        ['Ctrl + Z', undoEnabled
          ? 'Undo the last edit'
          : 'Unavailable — this grid saves each cell as you edit it'],
      ],
    },
  ]

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        title="Keyboard shortcuts"
        className={cn(
          'flex items-center justify-center h-8 w-8 rounded-md border transition-colors',
          open
            ? 'border-primary/50 bg-primary/10 text-primary'
            : 'border-border bg-surface text-muted-foreground hover:text-foreground',
        )}
      >
        <Keyboard className="h-3.5 w-3.5" />
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-[23rem] max-h-[26rem] overflow-y-auto rounded-md border border-border bg-surface shadow-xl p-3">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground pb-2">
            Keyboard shortcuts
          </p>
          {groups.map((g) => (
            <div key={g.title} className="pb-2 last:pb-0">
              <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground/70 pb-1">
                {g.title}
              </p>
              {g.items.map(([keys, what]) => (
                <div key={keys} className="flex items-start gap-3 py-0.5">
                  <kbd className="shrink-0 w-32 text-[10px] font-mono rounded border border-border bg-muted/40 px-1.5 py-0.5 text-foreground text-center">
                    {keys}
                  </kbd>
                  <span className="text-xs text-muted-foreground leading-5">{what}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

// ── Columns picker (visibility toggle + drag-to-reorder dropdown) ──────────

function ColumnsPicker({
  fields, overrides, hidden, onToggle, onReorder,
}: {
  fields: FieldLite[]
  overrides: Record<string, ColumnOverride>
  hidden: Set<string>
  onToggle: (name: string) => void
  onReorder: (names: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [open])

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }))

  const handleDragEnd = (e: DragEndEvent) => {
    const { active, over } = e
    if (!over || active.id === over.id) return
    const oldIdx = fields.findIndex((f) => f.name === active.id)
    const newIdx = fields.findIndex((f) => f.name === over.id)
    if (oldIdx < 0 || newIdx < 0) return
    onReorder(arrayMove(fields.map((f) => f.name), oldIdx, newIdx))
  }

  const totalCount = fields.length
  const visibleCount = totalCount - hidden.size

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        title="Show / hide columns · drag to reorder"
        className={cn(
          'flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border transition-colors',
          open || hidden.size > 0
            ? 'border-primary/50 bg-primary/10 text-primary'
            : 'border-border bg-surface text-muted-foreground hover:text-foreground',
        )}
      >
        <Columns3 className="h-3.5 w-3.5" />
        Columns
        {hidden.size > 0 && (
          <span className="text-[10px] font-semibold">{visibleCount}/{totalCount}</span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-64 rounded-md border border-border bg-surface shadow-xl p-2">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground px-1 pb-1">
            Columns — drag to reorder
          </p>
          <div className="max-h-80 overflow-y-auto">
            <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
              <SortableContext items={fields.map((f) => f.name)} strategy={verticalListSortingStrategy}>
                {fields.map((f) => {
                  const ov = overrides[f.name] ?? {}
                  const isHardHidden = !!ov.hidden
                  const isHidden = isHardHidden || hidden.has(f.name)
                  const label = ov.display_label || f.label || f.name
                  return (
                    <SortableColumnRow
                      key={f.name}
                      name={f.name}
                      label={label}
                      isHidden={isHidden}
                      isHardHidden={isHardHidden}
                      onToggle={() => !isHardHidden && onToggle(f.name)}
                    />
                  )
                })}
              </SortableContext>
            </DndContext>
          </div>
          <div className="flex justify-between gap-2 pt-2 mt-1 border-t border-border text-[11px]">
            <button
              onClick={() => fields.forEach((f) => { if (hidden.has(f.name)) onToggle(f.name) })}
              className="text-muted-foreground hover:text-foreground"
            >
              Show all
            </button>
            <button
              onClick={() => fields.forEach((f) => { if (!overrides[f.name]?.hidden && !hidden.has(f.name)) onToggle(f.name) })}
              className="text-muted-foreground hover:text-foreground"
            >
              Hide all
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

function SortableColumnRow({
  name, label, isHidden, isHardHidden, onToggle,
}: {
  name: string
  label: string
  isHidden: boolean
  isHardHidden: boolean
  onToggle: () => void
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: name })
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
  } as React.CSSProperties
  return (
    <div
      ref={setNodeRef}
      style={style}
      className={cn(
        'flex items-center gap-1.5 px-1.5 py-1 rounded text-xs hover:bg-muted/30 transition-colors',
        isHidden && 'opacity-60',
      )}
    >
      <button
        {...attributes}
        {...listeners}
        className="cursor-grab active:cursor-grabbing text-muted-foreground/30 hover:text-muted-foreground shrink-0"
        title="Drag to reorder"
      >
        <GripVertical className="h-3 w-3" />
      </button>
      <button
        onClick={onToggle}
        disabled={isHardHidden}
        className="flex items-center gap-1.5 flex-1 min-w-0 text-left disabled:cursor-not-allowed"
        title={isHardHidden ? 'Hidden at the grid level — change in Configure' : isHidden ? 'Show column' : 'Hide column'}
      >
        {isHidden ? <EyeOff className="h-3 w-3 text-muted-foreground shrink-0" /> : <Eye className="h-3 w-3 text-foreground shrink-0" />}
        <span className="truncate">{label}</span>
        {isHardHidden && <span className="ml-auto text-[9px] uppercase text-muted-foreground/60">grid-hidden</span>}
      </button>
    </div>
  )
}

// ── Sortable header cell ────────────────────────────────────────────────────

function SortableHeaderCell({
  field, override, sortDir, onSort, width, onResize, onAutoFit, frozenLeft,
}: {
  field: FieldLite
  override: ColumnOverride
  sortDir: 'asc' | 'desc' | null
  onSort: () => void
  width: number | undefined
  onResize: (next: number) => void
  onAutoFit: () => void
  /** px offset when this is the pinned leading column; undefined = scrolls. */
  frozenLeft?: number
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: field.name })
  // `position: sticky` and dnd-kit's drag transform fight each other, so the
  // pin is dropped for the duration of a drag — the column follows the cursor
  // instead of staying glued to the left edge, which is what the user wants
  // while reordering anyway. `relative` is the non-frozen default because the
  // resize handle is absolutely positioned against this cell; `sticky` is
  // equally a containing block, so the handle keeps working either way.
  const frozen = frozenLeft !== undefined && !isDragging
  const style = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : 1,
    ...(width ? { width, minWidth: width, maxWidth: width } : {}),
    ...(frozen ? { position: 'sticky' as const, left: frozenLeft, zIndex: 3 } : { position: 'relative' as const }),
  } as React.CSSProperties

  // Mouse-down on the resize handle starts a global mousemove listener;
  // we read deltaX from the original click position and clamp to a
  // reasonable min/max so users can't accidentally collapse a column to
  // zero or stretch it past the viewport. mouseup tears the listeners
  // down. The handle stops propagation so it doesn't double as the
  // sort or drag-to-reorder click.
  const startResize = (e: React.MouseEvent) => {
    e.preventDefault()
    e.stopPropagation()
    const startX = e.clientX
    const startW = width ?? (e.currentTarget.parentElement?.getBoundingClientRect().width ?? 180)
    const onMove = (mv: MouseEvent) => {
      const next = Math.min(800, Math.max(60, Math.round(startW + (mv.clientX - startX))))
      onResize(next)
    }
    const onUp = () => {
      window.removeEventListener('mousemove', onMove)
      window.removeEventListener('mouseup', onUp)
    }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup', onUp)
  }

  return (
    <th
      ref={setNodeRef}
      style={style}
      className={cn(
        'px-3 py-2.5 text-left font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border select-none group/col',
        // Opaque background + edge shadow only while actually pinned, so the
        // scrolling columns pass behind it rather than showing through.
        frozen && 'bg-surface border-r shadow-[2px_0_4px_-2px_rgba(0,0,0,0.15)]',
      )}
    >
      <div className="flex items-center gap-1 pr-2">
        <button
          {...attributes}
          {...listeners}
          className="cursor-grab active:cursor-grabbing text-muted-foreground/30 hover:text-muted-foreground"
          title="Drag to reorder column"
        >
          <GripVertical className="h-3 w-3" />
        </button>
        <button
          onClick={onSort}
          className="flex items-center gap-1 hover:text-foreground transition-colors min-w-0"
          title="Click to sort"
        >
          <span className="truncate">{resolveColumnLabel(field, override)}</span>
          {sortDir === 'asc'  ? <ArrowUp className="h-3 w-3 text-primary shrink-0" />
            : sortDir === 'desc' ? <ArrowDown className="h-3 w-3 text-primary shrink-0" />
            : <ChevronsUpDown className="h-3 w-3 opacity-30 shrink-0" />}
        </button>
      </div>
      {/* Resize handle on the right edge — drag to widen / narrow, double-
          click to clear the locked width and fall back to auto. */}
      <div
        onMouseDown={startResize}
        onDoubleClick={(e) => { e.stopPropagation(); onAutoFit() }}
        className="absolute top-0 right-0 h-full w-1.5 cursor-col-resize opacity-0 group-hover/col:opacity-100 hover:!opacity-100 transition-opacity bg-primary/40 hover:bg-primary/80"
        title="Drag to resize · double-click to reset"
      />
    </th>
  )
}
