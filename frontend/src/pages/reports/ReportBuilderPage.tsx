import { useEffect, useRef, useState, useMemo } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Save, CheckCircle2, BarChart3, GripVertical, Eye, EyeOff, Table2, Code2, ChevronRight } from 'lucide-react'
import {
  DndContext, PointerSensor, useSensor, useSensors, closestCenter,
  type DragEndEvent,
} from '@dnd-kit/core'
import {
  SortableContext, verticalListSortingStrategy, useSortable, arrayMove,
} from '@dnd-kit/sortable'
import type { DraggableAttributes, DraggableSyntheticListeners } from '@dnd-kit/core'
import { CSS } from '@dnd-kit/utilities'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { fieldsApi } from '@/api/fields'
import { viewsApi } from '@/api/views'
import { lookupsApi } from '@/api/lookups'
import { designerApi } from '@/api/designer'
import { Input, Textarea } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Badge } from '@/components/ui/badge'
import { FIELD_TYPE_GROUPS } from '@/utils/constants'
import { cn } from '@/utils/cn'
import { ColorSwatchPicker, defaultColorForIndex } from '@/components/ui/color-swatch-picker'
import { LookupColumnMap, RelationColumnMap } from '@/components/columns/ColumnMapEditor'
import { RelationDisplayFieldSelect } from '@/components/ui/RelationPickerCell'
import {
  FilterBuilder, REPORT_TYPES,
  type ReportFilter, type ReportColumnOverride, type RowColorCoding,
} from './reportEditShared'

// Wraps one column row so it can be dragged to reorder. Mirrors the pattern in
// DataGridBuilderPage — the grip (passed as `handle`) is the drag handle; the
// rest of the row stays interactive.
function SortableColumnRow({
  id, className, children,
}: {
  id: string
  className?: string
  children: (handle: { attributes: DraggableAttributes; listeners: DraggableSyntheticListeners }) => React.ReactNode
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id })
  const style: React.CSSProperties = {
    transform: CSS.Transform.toString(transform),
    transition,
    opacity: isDragging ? 0.5 : undefined,
    zIndex: isDragging ? 10 : undefined,
    position: isDragging ? 'relative' : undefined,
  }
  return (
    <div ref={setNodeRef} style={style} className={className}>
      {children({ attributes, listeners })}
    </div>
  )
}

const COLS_GRID = 'grid-cols-[20px_minmax(120px,1.4fr)_minmax(120px,1.4fr)_minmax(110px,1fr)_72px_44px]'

const REPORT_EXCLUDED_TYPES = new Set(['sequence', 'select', 'multi_select'])

export function ReportBuilderPage() {
  const { orgId, appId, reportId } = useParams<{ orgId: string; appId: string; reportId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [sourceType, setSourceType] = useState<'table' | 'view'>('table')
  const [tableId, setTableId] = useState('')
  const [viewId, setViewId] = useState('')
  const [reportType, setReportType] = useState('table')
  const [groupBy, setGroupBy] = useState('')
  const [filters, setFilters] = useState<ReportFilter[]>([])
  const [columnOverrides, setColumnOverrides] = useState<Record<string, ReportColumnOverride>>({})
  const [rowColorCoding, setRowColorCoding] = useState<RowColorCoding | null>(null)
  const [savedAt, setSavedAt] = useState<number | null>(null)
  const [expandedCols, setExpandedCols] = useState<Set<string>>(new Set())
  const toggleColExpanded = (col: string) => {
    setExpandedCols((prev) => {
      const next = new Set(prev)
      if (next.has(col)) next.delete(col)
      else next.add(col)
      return next
    })
  }
  const hydratedForRef = useRef<string | null>(null)

  const { data: report } = useQuery({
    queryKey: ['report', reportId],
    queryFn: () => reportsApi.get(orgId!, appId!, reportId!),
    enabled: !!reportId,
  })

  const { data: reportData } = useQuery({
    queryKey: ['report-data', reportId, '', 0, 500],
    queryFn: () => reportsApi.getData(reportId!, 500, 0, ''),
    enabled: !!reportId,
    staleTime: 30_000,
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

  const { data: fields = [] } = useQuery({
    queryKey: ['fields', tableId],
    queryFn: () => fieldsApi.list(orgId!, tableId),
    enabled: !!orgId && !!tableId && sourceType === 'table',
    staleTime: 60_000,
  })

  const { data: appLookups = [] } = useQuery({
    queryKey: ['lookups', appId],
    queryFn: () => lookupsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: appTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: appRelationships = [] } = useQuery({
    queryKey: ['relationships', orgId, appId],
    queryFn: () => designerApi.listRelationships(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const relatedTableByFieldId = useMemo(() => {
    const m: Record<string, string> = {}
    for (const r of appRelationships) {
      if (r.from_field_id && r.to_table_id) m[r.from_field_id] = r.to_table_id
      if (r.to_field_id && r.from_table_id) m[r.to_field_id] = r.from_table_id
    }
    return m
  }, [appRelationships])

  const tableNameById = useMemo(
    () => Object.fromEntries(appTables.map((t) => [t.id, t.display_name || t.name])),
    [appTables],
  )

  const fieldByName = useMemo(
    () => Object.fromEntries(fields.map((f) => [f.name, f])),
    [fields],
  )

  const fieldTypeMap = useMemo(() => {
    const map: Record<string, string> = {}
    for (const f of fields) map[f.name] = f.field_type
    return map
  }, [fields])

  const colorFieldDistinctValues = useMemo(() => {
    const field = rowColorCoding?.field
    if (!field || !reportData?.rows) return []
    const seen = new Set<string>()
    const values: string[] = []
    for (const row of reportData.rows) {
      const v = String(row[field] ?? '').trim()
      if (v && v !== 'null' && v !== 'undefined' && !seen.has(v)) { seen.add(v); values.push(v) }
    }
    return values
  }, [rowColorCoding?.field, reportData])

  const config = (report?.config ?? {}) as {
    group_by?: string
    filters?: ReportFilter[]
    columns?: string[]
    column_overrides?: Record<string, ReportColumnOverride>
    row_color_coding?: RowColorCoding
  }

  // One-time hydration: prefer persisted column_overrides; otherwise migrate
  // the legacy config.columns visibility list into overrides. Gated on both
  // the report and its data columns being loaded. Keyed on report.id so
  // background refetches of reportData don't clobber unsaved edits.
  useEffect(() => {
    if (!report || !reportData) return
    if (hydratedForRef.current === report.id) return
    hydratedForRef.current = report.id
    setName(report.name)
    setDescription(report.description ?? '')
    setReportType(report.report_type)
    setSourceType(report.view_id ? 'view' : 'table')
    setTableId(report.table_id ?? '')
    setViewId(report.view_id ?? '')
    setGroupBy(config.group_by ?? '')
    setFilters(config.filters ?? [])
    setRowColorCoding(config.row_color_coding ?? null)

    const existing = config.column_overrides
    if (existing && Object.keys(existing).length) {
      setColumnOverrides(existing)
    } else {
      const legacy = config.columns ?? []
      const allCols = reportData.columns ?? []
      const next: Record<string, ReportColumnOverride> = {}
      allCols.forEach((c, i) => {
        const visible = legacy.length === 0 || legacy.includes(c)
        const ov: ReportColumnOverride = { sort_order: i }
        if (!visible) ov.hidden = true
        next[c] = ov
      })
      setColumnOverrides(next)
    }
  }, [report?.id, reportData])

  const updateMutation = useMutation({
    mutationFn: () =>
      reportsApi.update(orgId!, appId!, reportId!, {
        name,
        description: description || null,
        report_type: reportType as never,
        table_id: sourceType === 'table' ? tableId : null,
        view_id: sourceType === 'view' ? viewId : null,
        config: {
          ...config,
          group_by: groupBy || undefined,
          filters: filters.filter((f) => f.field),
          column_overrides: columnOverrides,
          row_color_coding: rowColorCoding ?? undefined,
          // column_overrides is now authoritative — drop the legacy list.
          columns: undefined,
        },
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['report', reportId] })
      qc.invalidateQueries({ queryKey: ['report-data', reportId] })
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setSavedAt(Date.now())
    },
  })

  const setOverride = (col: string, patch: Partial<ReportColumnOverride>) => {
    setColumnOverrides((prev) => {
      const next = { ...(prev[col] ?? {}), ...patch }
      // Drop lookup/relation fields when switching away from those types.
      if (next.field_type_override !== 'lookup') {
        delete (next as { lookup_id?: string }).lookup_id
        delete (next as { lookup_field_map?: unknown }).lookup_field_map
      }
      if (next.field_type_override !== 'relation') {
        delete (next as { relation_table_id?: string }).relation_table_id
        delete (next as { relation_field_map?: unknown }).relation_field_map
        delete (next as { relation_display_field?: string }).relation_display_field
      }
      // Strip empty/undefined so the backend doesn't store noise.
      const cleaned: ReportColumnOverride = {}
      if (next.display_label) cleaned.display_label = next.display_label
      if (next.field_type_override) cleaned.field_type_override = next.field_type_override
      if (typeof next.width === 'number' && next.width > 0) cleaned.width = next.width
      if (next.hidden) cleaned.hidden = true
      if (typeof next.sort_order === 'number') cleaned.sort_order = next.sort_order
      if (next.field_type_override === 'lookup') {
        if (next.lookup_id) cleaned.lookup_id = next.lookup_id
        if (next.lookup_field_map?.length) cleaned.lookup_field_map = next.lookup_field_map
      }
      if (next.field_type_override === 'relation') {
        if (next.relation_table_id) cleaned.relation_table_id = next.relation_table_id
        if (next.relation_display_field) cleaned.relation_display_field = next.relation_display_field
        if (next.relation_field_map?.length) cleaned.relation_field_map = next.relation_field_map
      }
      const result = { ...prev }
      // Keep the entry even when "empty" if it carries a sort_order, so column
      // ordering survives; only drop when truly nothing is set.
      if (Object.keys(cleaned).length === 0) delete result[col]
      else result[col] = cleaned
      return result
    })
  }

  // Columns come from the data payload, ordered by sort_order then natural order.
  const orderedColumns = useMemo(() => {
    const cols = reportData?.columns ?? []
    return [...cols].sort((a, b) => {
      const ao = columnOverrides[a]?.sort_order
      const bo = columnOverrides[b]?.sort_order
      if (ao !== undefined && bo !== undefined) return ao - bo
      if (ao !== undefined) return -1
      if (bo !== undefined) return 1
      return 0
    })
  }, [reportData, columnOverrides])

  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }))
  const handleColReorder = (event: DragEndEvent) => {
    const { active, over } = event
    if (!over || active.id === over.id) return
    const names = orderedColumns
    const oldIndex = names.indexOf(String(active.id))
    const newIndex = names.indexOf(String(over.id))
    if (oldIndex < 0 || newIndex < 0) return
    const reordered = arrayMove(names, oldIndex, newIndex)
    setColumnOverrides((prev) => {
      const next = { ...prev }
      reordered.forEach((nm, i) => {
        next[nm] = { ...(next[nm] ?? {}), sort_order: i }
      })
      return next
    })
  }

  const justSaved = savedAt && Date.now() - savedAt < 2500
  const isTableReport = reportType === 'table'

  return (
    <div className="flex flex-col h-full overflow-y-auto">
      {/* Header */}
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/reports/${reportId}`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
            <BarChart3 className="h-5 w-5 text-muted-foreground" />
            {report?.name ?? 'Report'}
          </h1>
        </div>
        <Badge variant="secondary" className="ml-2">report</Badge>
        <div className="ml-auto flex items-center gap-2">
          {justSaved && (
            <span className="flex items-center gap-1 text-xs text-success">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Saved
            </span>
          )}
          <button
            onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/reports/${reportId}`)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
          >
            <Eye className="h-3.5 w-3.5" />
            View
          </button>
          <button
            onClick={() => updateMutation.mutate()}
            disabled={updateMutation.isPending || !name.trim()}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50 text-sm font-medium transition-colors"
          >
            <Save className="h-3.5 w-3.5" />
            Save
          </button>
        </div>
      </div>

      <div className="grid grid-cols-[300px_1fr] gap-6">
        {/* Left: meta */}
        <div className="flex flex-col gap-3">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Report Meta</p>
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} />
          <Textarea
            label="Description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What this report shows and who uses it."
            rows={3}
          />

          {/* Data source */}
          <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
            <p className="text-sm font-medium text-foreground">Data Source</p>
            <div className="grid grid-cols-2 gap-2">
              {(['table', 'view'] as const).map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => setSourceType(s)}
                  className={cn(
                    'flex items-center justify-center gap-2 rounded-md border px-3 py-2 text-sm transition-colors',
                    sourceType === s
                      ? 'border-primary bg-primary/10 text-primary font-medium'
                      : 'border-border text-muted-foreground hover:text-foreground hover:border-border/80',
                  )}
                >
                  {s === 'table' ? <Table2 className="h-4 w-4" /> : <Code2 className="h-4 w-4" />}
                  {s === 'table' ? 'Table' : 'SQL View'}
                </button>
              ))}
            </div>
            {sourceType === 'table' ? (
              <Select
                value={tableId}
                onValueChange={setTableId}
                options={tables.map((t) => ({ value: t.id, label: t.name }))}
                placeholder="Select a table…"
              />
            ) : (
              <Select
                value={viewId}
                onValueChange={setViewId}
                options={views.map((v) => ({ value: v.id, label: v.name }))}
                placeholder={views.length === 0 ? 'No views available' : 'Select a view…'}
              />
            )}
          </div>

          {/* Report settings */}
          <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
            <p className="text-sm font-medium text-foreground">Report Settings</p>
            <Select
              label="Report Type"
              value={reportType}
              onValueChange={setReportType}
              options={REPORT_TYPES}
            />
            {(reportType === 'summary' || reportType === 'chart') && (
              <Select
                label="Group By Column"
                value={groupBy}
                onValueChange={setGroupBy}
                options={(reportData?.columns ?? []).map((c) => ({ value: c, label: c }))}
                placeholder="Select column…"
              />
            )}
          </div>

          {/* Filters */}
          {isTableReport && (
            <div className="rounded-lg border border-border bg-muted/20 p-3">
              <FilterBuilder
                filters={filters}
                columns={reportData?.columns ?? []}
                onChange={setFilters}
              />
            </div>
          )}

          {/* Row Color Coding */}
          {isTableReport && (
            <div className="rounded-lg border border-border bg-muted/20 p-3 space-y-3">
              <p className="text-sm font-medium text-foreground">Row Color Coding</p>
              <select
                value={rowColorCoding?.field ?? ''}
                onChange={(e) => {
                  const field = e.target.value
                  if (!field) { setRowColorCoding(null); return }
                  if (rowColorCoding?.field === field) return
                  setRowColorCoding({ field, colors: {} })
                }}
                className="w-full h-8 text-xs bg-background border border-border rounded px-2 text-foreground"
              >
                <option value="">— None —</option>
                {(reportData?.columns ?? []).map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </select>
              {rowColorCoding && (() => {
                const unassignedValues = colorFieldDistinctValues.filter((v) => !(v in rowColorCoding.colors))
                return (
                  <>
                    {unassignedValues.length > 0 && (
                      <select
                        value=""
                        onChange={(e) => {
                          const val = e.target.value
                          if (!val) return
                          setRowColorCoding((prev) => prev ? {
                            ...prev,
                            colors: { ...prev.colors, [val]: defaultColorForIndex(Object.keys(prev.colors).length) },
                          } : prev)
                        }}
                        className="w-full h-8 text-xs bg-background border border-border rounded px-2 text-foreground"
                      >
                        <option value="">— Add a value —</option>
                        {unassignedValues.map((v) => (<option key={v} value={v}>{v}</option>))}
                      </select>
                    )}
                    <div className="space-y-1.5">
                      {Object.entries(rowColorCoding.colors).map(([val, color]) => (
                        <div key={val} className="flex items-center gap-2">
                          <ColorSwatchPicker
                            value={color}
                            onChange={(swatch) => setRowColorCoding((prev) =>
                              prev ? { ...prev, colors: { ...prev.colors, [val]: swatch } } : prev
                            )}
                          />
                          <span className="text-xs text-foreground truncate min-w-0 flex-1" title={val}>{val}</span>
                          <button
                            type="button"
                            onClick={() => setRowColorCoding((prev) => {
                              if (!prev) return prev
                              const { [val]: _drop, ...rest } = prev.colors
                              return { ...prev, colors: rest }
                            })}
                            className="text-muted-foreground hover:text-foreground text-xs leading-none shrink-0"
                            title={`Remove color coding for "${val}"`}
                          >×</button>
                        </div>
                      ))}
                    </div>
                  </>
                )
              })()}
            </div>
          )}
        </div>

        {/* Right: columns */}
        <div className="flex flex-col gap-3">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Columns</p>
          {!isTableReport ? (
            <p className="text-sm text-muted-foreground">
              Column configuration applies to table reports. Switch the report type to <span className="font-medium text-foreground">Table</span> to configure columns.
            </p>
          ) : (reportData?.columns ?? []).length === 0 ? (
            <p className="text-sm text-muted-foreground">No columns available — pick a data source with records.</p>
          ) : (
            <>
              <p className="text-[11px] text-muted-foreground">
                Override how each column appears in this report. Defaults shown when left blank. Drag to reorder.
              </p>
              <div className="rounded-lg border border-border overflow-hidden">
                <div className={`grid ${COLS_GRID} gap-2 px-3 py-2 bg-surface text-[11px] uppercase tracking-widest text-muted-foreground border-b border-border`}>
                  <div></div>
                  <div>Column</div>
                  <div>Display label</div>
                  <div>Render as</div>
                  <div>Width</div>
                  <div></div>
                </div>
                <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleColReorder}>
                  <SortableContext items={orderedColumns} strategy={verticalListSortingStrategy}>
                    <div className="divide-y divide-border">
                      {orderedColumns.map((col) => {
                        const ov = columnOverrides[col] ?? {}
                        const hidden = ov.hidden ?? false
                        const expanded = expandedCols.has(col)
                        const isLookup = ov.field_type_override === 'lookup'
                        const isRelation = ov.field_type_override === 'relation'
                        const canExpand = isLookup || isRelation
                        // Auto-resolve related table for table-based reports
                        const fld = fieldByName[col]
                        const autoRelatedTableId = sourceType === 'table'
                          ? (fld?.related_table_id ?? (fld?.id ? relatedTableByFieldId[fld.id] : null) ?? null)
                          : null
                        const effectiveRelatedTableId = autoRelatedTableId ?? ov.relation_table_id ?? null
                        const reportColOptions = (reportData?.columns ?? []).map((c) => ({ value: c, label: c }))
                        return (
                          <SortableColumnRow
                            key={col}
                            id={col}
                            className={`px-3 py-2 ${hidden ? 'opacity-50' : ''}`}
                          >
                            {(handle) => (
                              <>
                              <div className={`grid ${COLS_GRID} gap-2 items-center text-xs`}>
                                <button
                                  type="button"
                                  {...handle.attributes}
                                  {...handle.listeners}
                                  className="flex items-center justify-center cursor-grab active:cursor-grabbing touch-none text-muted-foreground/40 hover:text-muted-foreground"
                                  title="Drag to reorder column"
                                  aria-label={`Drag to reorder ${col}`}
                                >
                                  <GripVertical className="h-3.5 w-3.5" />
                                </button>
                                {canExpand ? (
                                  <button
                                    type="button"
                                    onClick={() => toggleColExpanded(col)}
                                    className="min-w-0 flex items-center gap-1 text-left group"
                                    title={expanded ? 'Collapse column config' : 'Expand column config'}
                                  >
                                    <ChevronRight className={`h-3 w-3 shrink-0 text-muted-foreground transition-transform ${expanded ? 'rotate-90' : ''}`} />
                                    <span className="truncate font-medium group-hover:text-primary" title={col}>{col}</span>
                                  </button>
                                ) : (
                                  <span className="min-w-0 truncate font-medium pl-4" title={col}>{col}</span>
                                )}
                                <input
                                  value={ov.display_label ?? ''}
                                  onChange={(e) => setOverride(col, { display_label: e.target.value })}
                                  placeholder={col}
                                  className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                                />
                                <select
                                  value={ov.field_type_override ?? ''}
                                  onChange={(e) => setOverride(col, { field_type_override: e.target.value || undefined })}
                                  className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
                                >
                                  <option value="">— default {fieldTypeMap[col] ? `(${fieldTypeMap[col]})` : ''} —</option>
                                  {FIELD_TYPE_GROUPS.map((group) => {
                                    const opts = group.options.filter((t) => !REPORT_EXCLUDED_TYPES.has(t.value))
                                    if (!opts.length) return null
                                    return (
                                      <optgroup key={group.label} label={group.label}>
                                        {opts.map((t) => (
                                          <option key={t.value} value={t.value}>{t.label}</option>
                                        ))}
                                      </optgroup>
                                    )
                                  })}
                                </select>
                                <input
                                  type="number"
                                  min={40}
                                  max={1000}
                                  value={ov.width ?? ''}
                                  onChange={(e) => setOverride(col, { width: e.target.value ? parseInt(e.target.value, 10) : undefined })}
                                  placeholder="auto"
                                  className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                                />
                                <button
                                  onClick={() => setOverride(col, { hidden: !hidden })}
                                  className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors justify-self-center"
                                  title={hidden ? 'Show column' : 'Hide column'}
                                >
                                  {hidden ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                                </button>
                              </div>

                              {/* Lookup secondary config */}
                              {isLookup && expanded && (
                                <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                                  <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                                    Lookup source
                                  </label>
                                  {appLookups.length === 0 ? (
                                    <p className="text-[11px] text-warning italic">No lookups defined in this app yet.</p>
                                  ) : (
                                    <select
                                      value={ov.lookup_id ?? ''}
                                      onChange={(e) => setOverride(col, { lookup_id: e.target.value || undefined })}
                                      className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                                    >
                                      <option value="">— select a lookup —</option>
                                      {appLookups.map((l) => (
                                        <option key={l.id} value={l.id}>{l.name} ({l.lookup_type})</option>
                                      ))}
                                    </select>
                                  )}
                                </div>
                              )}
                              {isLookup && ov.lookup_id && expanded && (
                                <LookupColumnMap
                                  orgId={orgId!}
                                  lookupId={ov.lookup_id}
                                  targetOptions={reportColOptions}
                                  value={ov.lookup_field_map ?? []}
                                  onChange={(next) => setOverride(col, { lookup_field_map: next })}
                                  defaultTarget={col}
                                />
                              )}

                              {/* Relation secondary config */}
                              {isRelation && expanded && (
                                autoRelatedTableId ? (
                                  <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                                    <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">Related table</label>
                                    <span className="text-foreground/80 font-medium">{tableNameById[autoRelatedTableId] ?? 'linked table'}</span>
                                    <span className="text-[10px] text-muted-foreground/60">from the column's relationship</span>
                                  </div>
                                ) : (
                                  <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                                    <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">Related table</label>
                                    <select
                                      value={ov.relation_table_id ?? ''}
                                      onChange={(e) => setOverride(col, { relation_table_id: e.target.value || undefined })}
                                      className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                                    >
                                      <option value="">— select a table —</option>
                                      {appTables.map((t) => (
                                        <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                                      ))}
                                    </select>
                                  </div>
                                )
                              )}
                              {isRelation && effectiveRelatedTableId && expanded && (
                                <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                                  <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">Display field</label>
                                  <RelationDisplayFieldSelect
                                    orgId={orgId!}
                                    relatedTableId={effectiveRelatedTableId}
                                    value={ov.relation_display_field ?? null}
                                    onChange={(v) => setOverride(col, { relation_display_field: v ?? undefined })}
                                  />
                                </div>
                              )}
                              {isRelation && effectiveRelatedTableId && expanded && (
                                <RelationColumnMap
                                  orgId={orgId!}
                                  relatedTableId={effectiveRelatedTableId}
                                  targetOptions={reportColOptions}
                                  value={ov.relation_field_map ?? []}
                                  onChange={(next) => setOverride(col, { relation_field_map: next })}
                                  defaultTarget={col}
                                />
                              )}
                              </>
                            )}
                          </SortableColumnRow>
                        )
                      })}
                    </div>
                  </SortableContext>
                </DndContext>
              </div>
            </>
          )}
        </div>
      </div>

    </div>
  )
}
