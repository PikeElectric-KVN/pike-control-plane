import React from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router-dom'
import {
  Plus, Trash2, Pencil, MoreVertical, Download, Upload, AlertCircle, Check,
  Search, X, ArrowUp, ArrowDown, ChevronsUpDown, ChevronDown, Columns3, Filter,
  Type, Hash, Calendar, ToggleLeft, Mail, Link, List, Paperclip,
  User, Phone, Fingerprint, AlignLeft, Clock, GripVertical,
  LayoutGrid, Table2, Kanban, CalendarDays, GanttChart, Users, ClipboardList,
  Expand, Save, BookmarkCheck, Star, Grid3x3, Maximize2, PenLine, Eye,
} from 'lucide-react'
import {
  DndContext,
  closestCenter,
  KeyboardSensor,
  PointerSensor,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core'
import {
  arrayMove,
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
  horizontalListSortingStrategy,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { useState, useRef, useEffect, useCallback, useMemo } from 'react'
import { tablesApi } from '@/api/tables'
import { fieldsApi } from '@/api/fields'
import { formsApi } from '@/api/forms'
import { FieldInput } from '@/pages/forms/FormEntryPage'
import { ImportDataModal } from '@/components/tables/ImportDataModal'
import { FormPopupModal } from '@/components/tables/FormPopupModal'
import { CellViewModal } from '@/components/tables/CellViewModal'
import { RulesPicker } from '@/components/rules/RulesPicker'
import { savedViewsApi } from '@/api/savedViews'
import { lookupsApi } from '@/api/lookups'
import { designerApi } from '@/api/designer'
import { actingAppOf, useOrgTableAccess } from '@/components/layout/orgTableAccess'
import { ReplicaBadge } from '@/components/sharing/ReplicaBadge'
import { UserPickerCell, UserDisplay } from '@/components/ui/UserPickerCell'
import { RelationPickerCell, RelationDisplay } from '@/components/ui/RelationPickerCell'
import { LookupCell, LookupDisplay } from '@/components/ui/LookupCell'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Input } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { fieldTypeGroupsForMode, HIDDEN_FIELD_TYPES, getFieldTypeLabel, USER_ID_SYSTEM_COLUMNS } from '@/utils/constants'
import { formatDate, formatDateTime, formatCurrency, formatNumber, formatPercent, fieldLabel } from '@/utils/formatters'
import type { Field, Table, TableRecord, SavedViewConfig, FormField } from '@/types'
import { FieldPreview } from '@/components/fields/FieldPreview'
import { useAuthStore } from '@/store/authStore'
import { LinkFieldPanel, type LinkPanelState } from '@/components/fields/LinkFieldPanel'
import { asRenderedField, linkOf } from '@/utils/links'
import { recordPagePath } from '@/utils/recordLabels'
import { USER_SOURCE_COLUMNS, type AutoFillEntry } from '@/utils/formDefaults'
import type { PaginatedResponse } from '@/api/client'
import { usePagination } from '@/hooks/usePagination'
import { useForm } from 'react-hook-form'
import { cn } from '@/utils/cn'
import { GalleryView } from './views/GalleryView'
import { KanbanView } from './views/KanbanView'
import { CalendarView } from './views/CalendarView'
import { TimelineView } from './views/TimelineView'
import { WorkloadView } from './views/WorkloadView'
import { MyTasksView } from './views/MyTasksView'
import { RecordDetailDrawer } from '@/components/tables/RecordDetailDrawer'
import { legacyFilterDict } from '@/components/tables/ColumnFilterControl'
import { SvgCell, FileCell } from '@/components/tables/FileAttachmentTools'
import {
  embedFilename,
  getDisplayableSrc,
  FILE_SIZE_LIMIT_BYTES,
  FILE_SIZE_LIMIT_LABEL,
  SVG_UPLOAD_LIMIT_BYTES,
  SVG_UPLOAD_LIMIT_LABEL,
  isStandaloneSvg,
  rasterToStandaloneSvg,
  svgValueToDisplayUri,
  unwrapSvgDataUri,
} from '@/components/tables/fileAttachmentUtils'
import { AttachmentAppProvider } from '@/components/tables/AttachmentContext'
import { integrationsApi } from '@/api/integrations'
type ViewType = 'grid' | 'gallery' | 'calendar' | 'kanban' | 'timeline' | 'workload' | 'mytasks'
interface EditingCell { rowId: string; fieldName: string }
interface FieldForm { name: string; is_required: boolean; is_unique: boolean; is_indexed: boolean }

const BOOLEAN_TYPES = new Set(['boolean', 'checkbox'])
const TEXTAREA_TYPES = new Set(['textarea', 'long_text', 'text_long'])

function inputTypeFor(ft: string): string {
  if (['number', 'integer', 'decimal', 'currency'].includes(ft)) return 'number'
  if (ft === 'date') return 'date'
  if (['datetime', 'timestamp'].includes(ft)) return 'datetime-local'
  if (ft === 'email') return 'email'
  if (ft === 'url') return 'url'
  return 'text'
}

function valueForInput(value: unknown, ft: string): string {
  if (value == null) return ''
  const s = String(value)
  if (ft === 'date') return s.includes('T') ? s.split('T')[0] : s
  if (['datetime', 'timestamp'].includes(ft)) {
    // datetime-local input needs YYYY-MM-DDThh:mm format
    const iso = s.endsWith('Z') || s.includes('+') ? s : s + 'Z'
    const d = new Date(iso)
    if (!isNaN(d.getTime())) {
      const pad = (n: number) => String(n).padStart(2, '0')
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
    }
  }
  return s
}

function formatDisplay(value: unknown, ft: string): string {
  if (value == null || value === '') return ''
  if (BOOLEAN_TYPES.has(ft)) return ''
  if (ft === 'date') return formatDate(String(value))
  if (['datetime', 'timestamp'].includes(ft)) return formatDateTime(String(value))
  if (ft === 'currency') return formatCurrency(value)
  if (ft === 'percent') return formatPercent(value)
  if (ft === 'number') return formatNumber(value)
  return String(value)
}

// ── Column header helpers ──────────────────────────────────────────────────────

function FieldTypeIcon({ type }: { type: string }) {
  const cls = 'h-3 w-3 shrink-0'
  switch (type) {
    case 'number': case 'integer': case 'decimal': case 'currency': case 'sequence':
      return <Hash className={cls} />
    case 'date':
      return <Calendar className={cls} />
    case 'datetime': case 'timestamp':
      return <Clock className={cls} />
    case 'boolean': case 'checkbox':
      return <ToggleLeft className={cls} />
    case 'email':
      return <Mail className={cls} />
    case 'url':
      return <Link className={cls} />
    case 'select': case 'multi_select':
      return <List className={cls} />
    case 'file':
      return <Paperclip className={cls} />
    case 'svg':
      return <PenLine className={cls} />
    case 'user':
      return <User className={cls} />
    case 'phone':
      return <Phone className={cls} />
    case 'uuid':
      return <Fingerprint className={cls} />
    case 'textarea': case 'long_text': case 'rich_text':
      return <AlignLeft className={cls} />
    case 'formula':
      return <span className="text-[11px] font-semibold leading-none text-primary/70 shrink-0">ƒ</span>
    default:
      return <Type className={cls} />
  }
}

function colHeaderTooltip(f: { name: string; field_type: string; is_primary_key: boolean; is_required: boolean; is_unique: boolean; is_indexed: boolean; is_system: boolean }): string {
  const flags: string[] = [f.field_type]
  if (f.is_primary_key) flags.push('primary key')
  if (f.is_required) flags.push('required')
  if (f.is_unique) flags.push('unique')
  if (f.is_indexed) flags.push('indexed')
  if (f.is_system) flags.push('system')
  return flags.join(' · ')
}

// ── Sub-components ────────────────────────────────────────────────────────────

function BooleanCell({ value, onChange }: { value: boolean; onChange: (v: boolean) => void }) {
  return (
    <button
      onClick={() => onChange(!value)}
      className={cn(
        'h-4 w-4 rounded border transition-colors focus:outline-none focus:ring-1 focus:ring-primary',
        value ? 'bg-primary border-primary' : 'border-input bg-transparent hover:border-primary/50',
      )}
    >
      {value && (
        <svg viewBox="0 0 12 12" fill="none" className="p-0.5">
          <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      )}
    </button>
  )
}

function ColumnMenu({ onEdit, onDelete }: { onEdit: () => void; onDelete: () => void }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [open])
  return (
    <div ref={ref} className="relative">
      <button onClick={(e) => { e.stopPropagation(); setOpen(v => !v) }}
        className="p-0.5 rounded text-muted-foreground/40 hover:text-foreground hover:bg-muted opacity-0 group-hover/col:opacity-100 transition-all">
        <MoreVertical className="h-3.5 w-3.5" />
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 min-w-[140px] rounded-md border border-border bg-card shadow-xl py-1" style={{ backgroundColor: 'hsl(var(--card))' }}>
          <button onClick={() => { setOpen(false); onEdit() }}
            className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-foreground hover:bg-muted/50 transition-colors">
            <Pencil className="h-3.5 w-3.5" />Edit Column
          </button>
          <button onClick={() => { setOpen(false); onDelete() }}
            className="w-full flex items-center gap-2 px-3 py-1.5 text-xs text-destructive hover:bg-destructive/10 transition-colors">
            <Trash2 className="h-3.5 w-3.5" />Delete Column
          </button>
        </div>
      )}
    </div>
  )
}

/**
 * Editor for the auto-populate rules of a lookup-typed field. Shows the
 * lookup's columns (auto-detected on resolve) and lets the user map each one
 * to a target field in the same table. At record-create / -update time, the
 * backend snapshots the resolved lookup row's column values into the chosen
 * target fields.
 */
function LookupAutoPopulateEditor({
  lookupId,
  tableId,
  thisFieldName,
  rules,
  onChange,
}: {
  lookupId: string
  tableId: string
  thisFieldName: string
  rules: Array<{ source_column: string; target_field_name: string }>
  onChange: (rules: Array<{ source_column: string; target_field_name: string }>) => void
}) {
  // Resolve the lookup once so we can list its columns. We use the first
  // option's keys plus the stored `columns` metadata to discover available
  // source columns.
  const { data: lookupDef } = useQuery({
    queryKey: ['lookup', lookupId],
    queryFn: () => lookupsApi.get(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const { data: lookupOptions = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  const { data: tableData } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get('', tableId),
    enabled: !!tableId,
    staleTime: 60_000,
  })

  // Source columns: always include `value` + `label` (every lookup has them),
  // then declared `columns` metadata, then any extras observed in resolved
  // options. This way single-column lookups still expose something useful.
  const sourceCols = (() => {
    const seen = new Set<string>()
    const out: string[] = []
    for (const k of ['value', 'label']) { seen.add(k); out.push(k) }
    for (const c of lookupDef?.columns ?? []) {
      if (c.name && !seen.has(c.name)) { seen.add(c.name); out.push(c.name) }
    }
    for (const opt of lookupOptions) {
      for (const k of Object.keys(opt.extras ?? {})) {
        if (!seen.has(k)) { seen.add(k); out.push(k) }
      }
    }
    return out
  })()

  // Target fields: every writable, non-formula field on this table other than
  // the lookup field itself.
  const targetFields = (tableData?.fields ?? []).filter((f) =>
    !f.is_primary_key && !f.is_system && f.field_type !== 'formula' && f.name !== thisFieldName,
  )

  const addRule = () =>
    onChange([...rules, { source_column: sourceCols[0] ?? '', target_field_name: '' }])
  const updateRule = (i: number, patch: Partial<{ source_column: string; target_field_name: string }>) =>
    onChange(rules.map((r, idx) => idx === i ? { ...r, ...patch } : r))
  const removeRule = (i: number) =>
    onChange(rules.filter((_, idx) => idx !== i))

  // Auto-map: for every discovered source column that shares a name with a
  // target field on this table, add a rule mapping source → target. Skips
  // rules that already exist (idempotent).
  const autoMapByName = () => {
    const existingPairs = new Set(rules.map((r) => `${r.source_column}->${r.target_field_name}`))
    const targetNames = new Set(targetFields.map((f) => f.name))
    const additions: Array<{ source_column: string; target_field_name: string }> = []
    for (const src of sourceCols) {
      if (!targetNames.has(src)) continue
      const pair = `${src}->${src}`
      if (existingPairs.has(pair)) continue
      additions.push({ source_column: src, target_field_name: src })
    }
    if (additions.length > 0) onChange([...rules, ...additions])
  }

  // Available lookup columns that are not yet covered by an existing rule.
  // Used only by the empty hint to nudge the user toward Auto-map.
  const autoMappableCount = sourceCols.filter(
    (c) => targetFields.some((f) => f.name === c) &&
      !rules.some((r) => r.source_column === c && r.target_field_name === c),
  ).length

  return (
    <div className="border border-accent/30 rounded-md p-3 space-y-2 bg-accent/5">
      <div className="flex items-center justify-between">
        <p className="text-xs font-medium text-accent uppercase tracking-wider">Auto-populate</p>
        {autoMappableCount > 0 && (
          <button
            type="button"
            onClick={autoMapByName}
            className="text-[11px] text-primary hover:underline"
            title="Add a rule for each lookup column whose name matches a field on this table"
          >
            Auto-map {autoMappableCount} matching
          </button>
        )}
      </div>
      <p className="text-[11px] text-muted-foreground">
        When a value is picked for this field, copy lookup columns into other fields on this table. Snapshot at pick time.
      </p>

      {rules.length === 0 ? (
        <p className="text-xs text-muted-foreground italic">
          No rules yet — click <span className="font-medium text-primary">Add rule</span> below to map a lookup column to a target field on this table.
        </p>
      ) : (
        <div className="space-y-1.5">
          {rules.map((rule, i) => {
            const targetMissing = !!rule.target_field_name &&
              !targetFields.some((f) => f.name === rule.target_field_name)
            return (
              <div key={i} className="grid grid-cols-[1fr_auto_1fr_auto] gap-1.5 items-center">
                {sourceCols.length > 0 ? (
                  <select
                    value={rule.source_column}
                    onChange={(e) => updateRule(i, { source_column: e.target.value })}
                    className="h-7 text-xs rounded border border-border bg-background px-1.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  >
                    <option value="">— lookup column —</option>
                    {sourceCols.map((c) => <option key={c} value={c}>{c}</option>)}
                    {/* Preserve a value that isn't in the discovered list */}
                    {rule.source_column && !sourceCols.includes(rule.source_column) && (
                      <option value={rule.source_column}>{rule.source_column} (manual)</option>
                    )}
                  </select>
                ) : (
                  <input
                    value={rule.source_column}
                    onChange={(e) => updateRule(i, { source_column: e.target.value })}
                    placeholder="lookup column"
                    className="h-7 text-xs rounded border border-border bg-background px-1.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                )}
                <span className="text-[11px] text-muted-foreground">→</span>
                <select
                  value={rule.target_field_name}
                  onChange={(e) => updateRule(i, { target_field_name: e.target.value })}
                  className={cn(
                    'h-7 text-xs rounded border bg-background px-1.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary',
                    targetMissing ? 'border-destructive' : 'border-border',
                  )}
                  title={targetMissing ? 'This field no longer exists on the table — pick a different target.' : undefined}
                >
                  <option value="">— target field —</option>
                  {targetFields.map((f) => (
                    <option key={f.id} value={f.name}>{f.label || f.name}</option>
                  ))}
                  {/* Preserve a stored target that's no longer on the table so the
                   *  user can see/replace it instead of it silently disappearing. */}
                  {targetMissing && (
                    <option value={rule.target_field_name}>{rule.target_field_name} (missing)</option>
                  )}
                </select>
                <button
                  onClick={() => removeRule(i)}
                  className="p-1 text-muted-foreground/40 hover:text-destructive"
                  title="Remove rule"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
            )
          })}
        </div>
      )}

      <button
        onClick={addRule}
        className="flex items-center gap-1 text-xs text-primary hover:underline"
      >
        <Plus className="h-3 w-3" /> Add rule
      </button>
    </div>
  )
}


function FieldCheckbox({ label, checked, onChange, hint }: { label: string; checked: boolean; onChange: (v: boolean) => void; hint?: string }) {
  return (
    <label className="flex items-start gap-2.5 cursor-pointer select-none">
      <div className="relative mt-0.5">
        <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="sr-only" />
        <div className={cn('h-4 w-4 rounded border transition-colors', checked ? 'bg-primary border-primary' : 'border-input bg-transparent')}>
          {checked && (
            <svg viewBox="0 0 12 12" fill="none" className="absolute inset-0 p-0.5">
              <path d="M2 6l3 3 5-5" stroke="white" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          )}
        </div>
      </div>
      <div>
        <p className="text-sm text-foreground">{label}</p>
        {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
      </div>
    </label>
  )
}

function SortableFieldRow({ field, hidden, onToggle }: {
  field: Field
  hidden: Set<string>
  onToggle: (name: string) => void
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: field.id })
  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      className={cn('flex items-center gap-1.5 px-1.5 py-1 rounded hover:bg-muted/50 select-none', isDragging && 'opacity-50 bg-muted/50 z-50')}
    >
      <button
        type="button"
        className="text-muted-foreground/50 hover:text-muted-foreground cursor-grab active:cursor-grabbing shrink-0 touch-none"
        {...attributes}
        {...listeners}
      >
        <GripVertical className="h-3.5 w-3.5" />
      </button>
      <label className="flex items-center gap-2 flex-1 cursor-pointer min-w-0">
        <input type="checkbox" checked={!hidden.has(field.name)} onChange={() => onToggle(field.name)}
          className="h-3.5 w-3.5 rounded accent-primary shrink-0" />
        <span className="text-xs text-foreground truncate">{fieldLabel(field)}</span>
        <Badge variant="outline" className="text-[9px] ml-auto shrink-0">{field.field_type}</Badge>
      </label>
    </div>
  )
}

// Draggable column header cell for the grid
function SortableColumnHeader({ field, children, width }: {
  field: Field
  children: React.ReactNode
  width: number
}) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: field.id })
  return (
    <th
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition, width, minWidth: width, maxWidth: width, opacity: isDragging ? 0.5 : 1 }}
      className="py-0 text-left font-medium text-muted-foreground whitespace-nowrap group/col relative bg-muted/90 backdrop-blur-sm"
    >
      {/* Drag handle — visible on hover */}
      <span
        {...attributes}
        {...listeners}
        className="absolute left-0 top-0 h-full w-3 flex items-center justify-center cursor-grab active:cursor-grabbing opacity-0 group-hover/col:opacity-60 hover:!opacity-100 transition-opacity z-10 touch-none"
        title="Drag to reorder column"
      >
        <GripVertical className="h-3 w-3 text-muted-foreground" />
      </span>
      {children}
    </th>
  )
}

// Column visibility + order picker popover
function ColumnPicker({ fields, hidden, onToggle, onReorder }: {
  fields: Field[]
  hidden: Set<string>
  onToggle: (name: string) => void
  onReorder: (newFields: Field[]) => void
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [open])

  const sensors = useSensors(
    useSensor(PointerSensor),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )

  function handleDragEnd(event: DragEndEvent) {
    const { active, over } = event
    if (over && active.id !== over.id) {
      const oldIndex = fields.findIndex(f => f.id === active.id)
      const newIndex = fields.findIndex(f => f.id === over.id)
      onReorder(arrayMove(fields, oldIndex, newIndex))
    }
  }

  const hiddenCount = hidden.size

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        title="Show/hide columns"
        className={cn(
          'flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border transition-colors',
          open || hiddenCount > 0
            ? 'border-primary/50 bg-primary/10 text-primary'
            : 'border-border bg-surface text-muted-foreground hover:text-foreground',
        )}
      >
        <Columns3 className="h-3.5 w-3.5" />
        Columns
        {hiddenCount > 0 && (
          <span className="text-[10px] font-semibold">{fields.length - hiddenCount}/{fields.length}</span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-56 rounded-md border border-border bg-surface shadow-xl p-2 space-y-0.5">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground px-1 pb-1">Columns — drag to reorder</p>
          <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleDragEnd}>
            <SortableContext items={fields.map(f => f.id)} strategy={verticalListSortingStrategy}>
              {fields.map((f) => (
                <SortableFieldRow key={f.id} field={f} hidden={hidden} onToggle={onToggle} />
              ))}
            </SortableContext>
          </DndContext>
        </div>
      )}
    </div>
  )
}

// Saved views dropdown
import type { TableSavedView } from '@/types'
function SavedViewsDropdown({ savedViews, onLoad, onDelete, onSetDefault, onSave }: {
  savedViews: TableSavedView[]
  onLoad: (sv: TableSavedView) => void
  onDelete: (id: string) => void
  onSetDefault: (id: string, isDefault: boolean) => void
  onSave: () => void
}) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!open) return
    const h = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', h)
    return () => document.removeEventListener('mousedown', h)
  }, [open])

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        title="Saved views"
        className={cn(
          'flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border transition-colors',
          open || savedViews.length > 0
            ? 'border-border bg-surface text-foreground'
            : 'border-border bg-surface text-muted-foreground hover:text-foreground',
        )}
      >
        <BookmarkCheck className="h-3.5 w-3.5" />
        Views
        {savedViews.length > 0 && <span className="text-[10px] font-semibold">{savedViews.length}</span>}
      </button>
      {open && (
        <div className="absolute right-0 top-full mt-1 z-50 w-56 rounded-md border border-border bg-surface shadow-xl p-2 flex flex-col gap-0.5">
          {savedViews.length === 0 && (
            <p className="text-[11px] text-muted-foreground px-2 py-1">No saved views yet.</p>
          )}
          {savedViews.map((sv) => (
            <div key={sv.id} className="flex items-center gap-1 rounded hover:bg-muted/40 px-1 group/sv">
              <button
                type="button"
                onClick={() => { onLoad(sv); setOpen(false) }}
                className="flex items-center gap-1.5 flex-1 py-1.5 text-xs text-foreground text-left"
              >
                <BookmarkCheck className="h-3 w-3 text-muted-foreground shrink-0" />
                <span className="flex-1 truncate">{sv.name}</span>
                {sv.is_default && (
                  <span className="text-[9px] font-semibold text-primary/70 bg-primary/10 px-1 py-0.5 rounded shrink-0">default</span>
                )}
              </button>
              <button
                type="button"
                onClick={() => onSetDefault(sv.id, !sv.is_default)}
                title={sv.is_default ? 'Remove default' : 'Set as default'}
                className={cn(
                  'p-0.5 transition-all shrink-0',
                  sv.is_default
                    ? 'text-primary/70 opacity-100'
                    : 'opacity-0 group-hover/sv:opacity-60 text-muted-foreground hover:text-primary',
                )}
              >
                <Star className={cn('h-3 w-3', sv.is_default && 'fill-primary/70')} />
              </button>
              <button
                type="button"
                onClick={() => onDelete(sv.id)}
                className="p-0.5 opacity-0 group-hover/sv:opacity-100 text-muted-foreground hover:text-destructive transition-all shrink-0"
              >
                <X className="h-3 w-3" />
              </button>
            </div>
          ))}
          <div className="pt-1 border-t border-border mt-0.5">
            <button
              type="button"
              onClick={() => { setOpen(false); onSave() }}
              className="flex items-center gap-1.5 w-full px-2 py-1.5 text-xs text-muted-foreground hover:text-foreground hover:bg-muted/40 rounded transition-colors"
            >
              <Save className="h-3 w-3" />
              Save current view…
            </button>
          </div>
        </div>
      )}
    </div>
  )
}

// CSV helpers
function recordsToCsv(headers: string[], rows: Record<string, unknown>[]): string {
  const esc = (v: unknown) => { const s = v == null ? '' : String(v); return s.includes(',') || s.includes('"') || s.includes('\n') ? `"${s.replace(/"/g, '""')}"` : s }
  return [headers.map(esc).join(','), ...rows.map(r => headers.map(h => esc(r[h])).join(','))].join('\n')
}

// ── Schema tab: DB-native column + relationship panel ───────────────────────
//
// Renders two stacked sections:
//   1. Columns — every field with its physical DB attributes (type, NOT NULL,
//      UNIQUE, indexed, PK/FK markers). Click a row to open the field editor.
//   2. Relationships — every FK relationship this table participates in,
//      both outgoing (this.col → other.id) and incoming (other.col → this.id),
//      with cardinality + a deep-link to the Database Designer for visual
//      editing on the canvas.
//
// This is the schema surface — purely physical. Anything presentation-layer
// (rules, linked forms, lookups, defaults, read-only flags) is managed
// elsewhere (Rules library, DataGrid column overrides, Form field settings).

// A staged (not-yet-created) column carries a temp id until it's saved.
const isTempFieldId = (id: string) => id.startsWith('__new_')

interface SchemaTabPanelProps {
  orgId: string
  appId: string
  tableId: string
  table: Table
  /** Fields with staged edits merged in (parent owns the staged state). */
  fields: Field[]
  /** Field ids staged for deletion — rendered struck-through until Save. */
  pendingDeletes: Set<string>
  /** Stage an inline edit (rename / type / constraints) — applied on Save. */
  onStageEdit: (fieldId: string, patch: Partial<Field>) => void
  /** Toggle a field's staged-deletion state. */
  onToggleDelete: (fieldId: string) => void
  /** Open the full Edit Field modal for a column (type + per-type config). */
  onEditField: (field: Field) => void
  tablesById: Array<{ id: string; name: string; display_name?: string | null }>
  onOpenDesigner: () => void
}

// Field types whose physical column type can be swapped inline without
// extra config. Lookup/relation/formula/sequence need extra parameters
// (target table, formula expression, sequence config) — for those, leave
// the type frozen and let users delete-and-recreate.
//
// Pike-special types that require extra provisioning beyond a column
// type change. Excluded from the inline dropdown's *target* options.
const SPECIAL_TYPES = new Set(['sequence', 'formula', 'relation', 'lookup'])

// Removed/deprecated types kept only for migration. Their type dropdown stays
// editable so authors can convert them to a supported Postgres type — the
// backend drops any FK and adds/alters the physical column as needed. Only
// `sequence` stays locked (switching it needs re-provisioning of its PG
// SEQUENCE object).
const CONVERTIBLE_LEGACY_TYPES = new Set(['relation', 'lookup', 'formula'])

function SchemaTabPanel({ orgId, appId, tableId, table, fields, pendingDeletes, onStageEdit, onToggleDelete, onEditField, tablesById, onOpenDesigner }: SchemaTabPanelProps) {
  const qc = useQueryClient()
  // The org's relationships — this screen and the DB Designer are org-level.
  const { data: relationships = [] } = useQuery({
    queryKey: ['relationships', orgId],
    queryFn: () => designerApi.listOrgRelationships(orgId),
    enabled: !!orgId,
  })

  // Inline-edit state for the column-name cell. Only one cell is editable
  // at a time. Toggle from a click on the name; commit on blur / Enter;
  // cancel on Esc. Edits are STAGED (onStageEdit) — applied only on Save.
  const [editingNameId, setEditingNameId] = useState<string | null>(null)
  const [nameDraft, setNameDraft] = useState('')

  const commitName = (f: Field) => {
    const next = nameDraft.trim()
    setEditingNameId(null)
    if (!next || next === f.name) return
    onStageEdit(f.id, { name: next })
  }

  // ── Relationship create / delete ──────────────────────────────────────────
  // The form is authored from the user's perspective on THIS table:
  //   • "Related table" = the other side of the relationship.
  //   • "Cardinality" = the perspective of THIS table looking outward
  //     ("this has many related" → one_to_many · "this has one related" → one_to_one).
  //   • The form figures out which side actually holds the FK column based on
  //     cardinality:
  //       one_to_many → FK lives on the RELATED table (the "many" side)
  //                     e.g. on Category: one_to_many → Products holds category_id
  //       one_to_one  → FK lives on THIS table (convention)
  //                     e.g. on User: one_to_one → users.profile_id → profiles.id
  // After submit, the DB row uses (from = FK holder, to = referenced PK).
  const [showRelForm, setShowRelForm] = useState(false)
  const [relCardinality, setRelCardinality] = useState<'one_to_many' | 'one_to_one'>('one_to_many')
  const [relRelatedTableId, setRelRelatedTableId] = useState('')
  const [relFkFieldId, setRelFkFieldId] = useState('')  // FK column on whichever side holds it
  const [relError, setRelError] = useState<string | null>(null)

  // Pre-load the related table's full field list (needed to find candidate FK
  // columns for one_to_many, and to resolve the related PK when one_to_one).
  const { data: relatedTable } = useQuery({
    queryKey: ['table', relRelatedTableId],
    queryFn: () => tablesApi.get(orgId, relRelatedTableId),
    enabled: !!relRelatedTableId,
  })

  // Reset the FK column whenever cardinality or related table changes, since
  // the candidate list comes from a different table in each case.
  useEffect(() => {
    setRelFkFieldId('')
  }, [relCardinality, relRelatedTableId])

  // Which side holds the FK + the candidate column list to pick from.
  // For one_to_many starting from this table, FK lives on the related table;
  // for one_to_one we keep it on this table (the convention).
  const fkHolderTable = relCardinality === 'one_to_many' ? relatedTable : { fields: table.fields }
  const fkCandidateFields = (fkHolderTable?.fields ?? []).filter((f) =>
    !f.is_system && !f.is_primary_key && f.field_type !== 'formula' && f.field_type !== 'sequence',
  )

  // PKs on each side — needed for the to_field_id resolution.
  const thisPkFieldId = table.fields.find((f) => f.is_primary_key)?.id ?? ''
  const relatedPkFieldId = relatedTable?.fields.find((f) => f.is_primary_key)?.id ?? ''

  const createRel = useMutation({
    mutationFn: () => {
      // one_to_many from THIS table's perspective: this (the "one"/parent) has
      // many related. Mirror the DB Designer's known-good payload — from = the
      // "one" side (this table, holds the referenced PK), to = the "many" side
      // (related table, holds the FK column). Previously this was inverted
      // (from/to swapped), so the relationship saved as the reverse direction
      // / many_to_one. (PITAI-288 redux)
      if (relCardinality === 'one_to_many') {
        return designerApi.createOrgRelationship(orgId, {
          from_table_id: table.id,
          to_table_id: relRelatedTableId,
          from_field_id: thisPkFieldId,
          to_field_id: relFkFieldId,
          relationship_type: 'one_to_many',
        })
      }
      return designerApi.createOrgRelationship(orgId, {
        from_table_id: table.id,
        to_table_id: relRelatedTableId,
        from_field_id: relFkFieldId,
        to_field_id: relatedPkFieldId,
        relationship_type: 'one_to_one',
      })
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['relationships', orgId] })
      qc.invalidateQueries({ queryKey: ['designer-layout', orgId] })
      qc.invalidateQueries({ queryKey: ['table', tableId] })
      setShowRelForm(false)
      setRelRelatedTableId('')
      setRelFkFieldId('')
      setRelCardinality('one_to_many')
      setRelError(null)
    },
    onError: (err: { response?: { data?: { detail?: string } }; message?: string }) => {
      setRelError(err?.response?.data?.detail ?? err?.message ?? 'Could not create the relationship.')
    },
  })

  const deleteRel = useMutation({
    mutationFn: (relId: string) => designerApi.deleteRelationship(orgId, appId, relId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['relationships', orgId] })
      qc.invalidateQueries({ queryKey: ['designer-layout', orgId] })
    },
  })

  const otherTables = tablesById.filter((t) => t.id !== table.id)
  const relatedTableName = otherTables.find((t) => t.id === relRelatedTableId)?.display_name
    ?? otherTables.find((t) => t.id === relRelatedTableId)?.name
    ?? 'related table'
  const fkHolderName = relCardinality === 'one_to_many' ? relatedTableName : table.name
  const submitReady = !!relRelatedTableId && !!relFkFieldId
    && (relCardinality === 'one_to_one' ? !!relatedPkFieldId : !!thisPkFieldId)

  const tableNameById = (id: string): string => {
    const t = tablesById.find((x) => x.id === id)
    return t?.display_name || t?.name || id
  }
  const fieldNameById = (id: string | null): string => {
    if (!id) return '—'
    const f = table.fields.find((x) => x.id === id)
    return f?.name ?? id
  }

  // The schema page only surfaces the two cardinalities that map cleanly to
  // a single foreign-key column: one_to_one and one_to_many. many_to_one is
  // just the reverse perspective of one_to_many, and many_to_many requires a
  // junction table — both belong on the Database Designer canvas where the
  // bigger story is visible.
  const SHOWN_TYPES = new Set(['one_to_one', 'one_to_many', 'many_to_one'])
  const visibleRelationships = relationships.filter((r) => SHOWN_TYPES.has(r.relationship_type))

  // Normalize every visible relationship into "this table's perspective" so
  // the rendered list always reads `currentTable.col → otherTable.col`,
  // regardless of which side the DB stores as `from`/`to` or whether it's
  // one_to_many vs many_to_one. The FK always lives on the "many"/child side;
  // we surface the relationship on BOTH sides (the child shows its FK column,
  // the parent shows the incoming reference).
  interface NormalizedRel {
    id: string
    leftCol: string
    rightTableName: string
    rightCol: string
    // Cardinality READ FROM THIS TABLE'S PERSPECTIVE: the FK-holder side reads
    // many_to_one (many of this → one other); the referenced side reads
    // one_to_many (one of this → many other).
    cardinality: 'one_to_many' | 'many_to_one' | 'one_to_one'
    thisFieldId: string | null   // FK column id on THIS side, when this side holds it
  }
  const thisTableRels: NormalizedRel[] = []
  for (const r of visibleRelationships) {
    const isThisFrom = r.from_table_id === table.id
    const isThisTo = r.to_table_id === table.id
    if (!isThisFrom && !isThisTo) continue

    // Locate the FK (the "many"/child side). By convention the FK lives on
    // the to_table for one_to_many / one_to_one, and on the from_table for
    // many_to_one.
    const childIsTo = r.relationship_type !== 'many_to_one'
    const childTableId = childIsTo ? r.to_table_id : r.from_table_id
    const parentTableId = childIsTo ? r.from_table_id : r.to_table_id
    const fkFieldId = childIsTo ? r.to_field_id : r.from_field_id
    const fkCol = r.fk_column_name ?? fieldNameById(fkFieldId)
    const isOneToOne = r.relationship_type === 'one_to_one'

    if (table.id === childTableId) {
      // This table holds the FK → "thisTable.<fk> → parentTable.id".
      // Many of THIS reference one OTHER ⇒ many_to_one from here.
      thisTableRels.push({
        id: r.id,
        leftCol: fkCol,
        rightTableName: tableNameById(parentTableId),
        rightCol: 'id',
        cardinality: isOneToOne ? 'one_to_one' : 'many_to_one',
        thisFieldId: fkFieldId,
      })
    } else {
      // This table is referenced → "thisTable.id → childTable.<fk>".
      // One of THIS is referenced by many OTHER ⇒ one_to_many from here.
      thisTableRels.push({
        id: r.id,
        leftCol: 'id',
        rightTableName: tableNameById(childTableId),
        rightCol: fkCol,
        cardinality: isOneToOne ? 'one_to_one' : 'one_to_many',
        thisFieldId: null,
      })
    }
  }

  // Show system / primary-key columns first so the readable order matches
  // how DBAs scan a schema: id, audit columns, then user-defined fields
  // in their natural order. Stable: within each bucket, original order is
  // preserved.
  const sortedFields = useMemo(() => {
    const sys: Field[] = []
    const user: Field[] = []
    for (const f of fields) {
      // Opaque binary / blob columns aren't authorable in Pike — hide
      // them from the Schema view to keep the listing meaningful.
      if (HIDDEN_FIELD_TYPES.has(f.field_type)) continue
      if (f.is_system || f.is_primary_key) sys.push(f)
      else user.push(f)
    }
    return [...sys, ...user]
  }, [fields])

  // Compute the set of field ids on THIS table that hold an FK so the
  // Columns table can show an "FK" marker next to them.
  const fkFieldIds = new Set<string>()
  for (const r of thisTableRels) {
    if (r.thisFieldId) fkFieldIds.add(r.thisFieldId)
  }
  // Also mark any column that physically carries a related_table_id — a
  // relation-typed column or a physical FK. This is the authoritative FK
  // signal (same one used to render Table-Link cells), so FK columns whose
  // relationship row lacks a from/to field id still get the tag. (PITAI-307)
  for (const f of fields) {
    if (f.related_table_id) fkFieldIds.add(f.id)
  }

  const cardinality = (rel: { relationship_type: string }, direction: 'outgoing' | 'incoming') => {
    // Flip the arrow for incoming so the cardinality reads correctly from
    // *this* table's perspective. e.g. a one_to_many "Orders → Customers"
    // appears on Customers as "← many Orders".
    if (direction === 'incoming') {
      switch (rel.relationship_type) {
        case 'one_to_many': return 'many ←'
        case 'many_to_one': return 'one ←'
        default: return rel.relationship_type.replace('_', ' ')
      }
    }
    return rel.relationship_type.replace('_', ' ') + ' →'
  }

  return (
    <div className="flex-1 min-h-0 overflow-y-auto space-y-4">
      {/* Columns section — edits commit inline (no popup modal). System
          columns and the primary key are render-only; everything else is
          a live control whose change triggers a PATCH /fields/{id}. */}
      <section className="rounded-lg border border-border bg-surface">
        <header className="flex items-center justify-between px-3 py-2 border-b border-border">
          <h2 className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">
            Columns ({fields.length})
          </h2>
          <span className="text-[11px] text-muted-foreground italic">
            Edit name, type, and constraints in the cells. Changes are staged — click <strong>Save</strong> to apply. Complex types (formula / lookup / relation / sequence) are frozen — delete and re-add to change them.
          </span>
        </header>
        <table className="w-full text-xs">
          <thead className="bg-background">
            <tr>
              <th className="px-3 py-2 text-left font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border">Column</th>
              <th className="px-3 py-2 text-left font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border">Type</th>
              <th className="px-3 py-2 text-center font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border w-20">NOT NULL</th>
              <th className="px-3 py-2 text-center font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border w-20">UNIQUE</th>
              <th className="px-3 py-2 text-center font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border w-20">INDEX</th>
              <th className="px-3 py-2 text-center font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border w-24">Key</th>
              <th className="px-3 py-2 border-b border-border w-12"></th>
            </tr>
          </thead>
          <tbody>
            {sortedFields.map((f) => {
              // A shared copy's schema comes only from the org that shares it.
              const locked = f.is_system || f.is_primary_key || !!table.share_subscription_id
              // Lock the type dropdown for system/PK columns and `sequence`
              // (its PG SEQUENCE can't be switched in place). Legacy/removed
              // types — currency/select and relation/lookup/formula — stay
              // editable so authors can migrate them to a Postgres-primitive
              // type (the backend handles the physical conversion).
              const typeLocked = locked || (SPECIAL_TYPES.has(f.field_type) && !CONVERTIBLE_LEGACY_TYPES.has(f.field_type))
              const isEditingName = editingNameId === f.id
              // Subtle background tint on system rows so the system-vs-user
              // boundary reads at a glance without needing a header.
              const sysRow = f.is_system || f.is_primary_key
              const stagedDelete = pendingDeletes.has(f.id)

              return (
              <tr key={f.id} className={cn('group hover:bg-muted/10', sysRow && 'bg-muted/10', stagedDelete && 'opacity-50 line-through')}>
                {/* Name — click to inline-edit. */}
                <td className="px-3 py-1.5 border-b border-border/40 align-middle">
                  {isEditingName ? (
                    <input
                      autoFocus
                      value={nameDraft}
                      onChange={(e) => setNameDraft(e.target.value)}
                      onBlur={() => commitName(f)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') commitName(f)
                        if (e.key === 'Escape') setEditingNameId(null)
                      }}
                      className="h-6 w-full bg-background border border-primary/50 rounded px-1.5 text-xs font-mono text-foreground focus:outline-none"
                    />
                  ) : (
                    <button
                      disabled={locked}
                      onClick={() => { if (!locked) { setNameDraft(f.name); setEditingNameId(f.id) } }}
                      className={cn(
                        'text-left w-full font-mono font-medium text-foreground',
                        !locked && 'hover:bg-muted/30 rounded px-1.5 -mx-1.5 py-0.5 cursor-text',
                        locked && 'cursor-default',
                      )}
                      title={locked ? 'System / primary-key columns can\'t be renamed' : 'Click to rename'}
                    >
                      {f.name}
                      {f.label && f.label !== f.name && (
                        <span className="block text-[10px] text-muted-foreground font-sans">{f.label}</span>
                      )}
                    </button>
                  )}
                </td>

                {/* Type — inline select for simple types, frozen otherwise.
                    Shows friendly labels ("Single Select" not "select") but
                    submits the canonical type string the backend expects. */}
                <td className="px-3 py-1.5 border-b border-border/40">
                  {typeLocked ? (
                    <span className="text-muted-foreground">
                      {getFieldTypeLabel(f.field_type)}
                    </span>
                  ) : (
                    <select
                      value={f.field_type}
                      onChange={(e) => onStageEdit(f.id, { field_type: e.target.value as Field['field_type'] })}
                      className="h-7 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary cursor-pointer"
                    >
                      {fieldTypeGroupsForMode(f.field_type, 'inline').map((group) => (
                        <optgroup key={group.label} label={group.label}>
                          {group.options.map((t) => (
                            <option key={t.value} value={t.value} disabled={t.disabled}>{t.label}</option>
                          ))}
                        </optgroup>
                      ))}
                    </select>
                  )}
                </td>

                {/* NOT NULL */}
                <td className="px-3 py-1.5 border-b border-border/40 text-center">
                  <input
                    type="checkbox"
                    checked={f.is_required}
                    disabled={locked}
                    onChange={(e) => onStageEdit(f.id, { is_required: e.target.checked })}
                    className="h-3.5 w-3.5 rounded accent-primary cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
                  />
                </td>

                {/* UNIQUE */}
                <td className="px-3 py-1.5 border-b border-border/40 text-center">
                  <input
                    type="checkbox"
                    checked={f.is_unique}
                    disabled={locked}
                    onChange={(e) => onStageEdit(f.id, { is_unique: e.target.checked })}
                    className="h-3.5 w-3.5 rounded accent-primary cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
                  />
                </td>

                {/* INDEX */}
                <td className="px-3 py-1.5 border-b border-border/40 text-center">
                  <input
                    type="checkbox"
                    checked={f.is_indexed}
                    disabled={f.is_system}
                    onChange={(e) => onStageEdit(f.id, { is_indexed: e.target.checked })}
                    className="h-3.5 w-3.5 rounded accent-primary cursor-pointer disabled:opacity-30 disabled:cursor-not-allowed"
                  />
                </td>

                {/* Key markers — static, not editable */}
                <td className="px-3 py-1.5 border-b border-border/40 text-center">
                  <div className="flex items-center justify-center gap-1">
                    {f.is_primary_key && <Badge variant="secondary" className="text-[9px]">PK</Badge>}
                    {fkFieldIds.has(f.id) && <Badge variant="outline" className="text-[9px]">FK</Badge>}
                    {f.is_system && <span className="text-[9px] uppercase tracking-wider text-muted-foreground/60">sys</span>}
                  </div>
                </td>

                {/* Actions — Edit (full config modal) + Delete (staged). */}
                <td className="px-3 py-1.5 border-b border-border/40 text-right whitespace-nowrap">
                  {!locked && (
                    <button
                      onClick={() => onEditField(f)}
                      className="p-1 rounded text-muted-foreground/50 hover:text-foreground hover:bg-muted transition-colors no-underline"
                      title="Edit field (type, formula, lookup, storage, default…)"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                  )}
                  {!locked && (
                    <button
                      onClick={() => onToggleDelete(f.id)}
                      className={cn(
                        'p-1 rounded transition-colors no-underline',
                        stagedDelete
                          ? 'text-warning hover:text-foreground'
                          : 'text-muted-foreground/50 hover:text-destructive hover:bg-destructive/10',
                      )}
                      title={stagedDelete ? 'Undo delete (keep this column)' : 'Delete column (applied on Save)'}
                    >
                      {stagedDelete ? <X className="h-3 w-3" /> : <Trash2 className="h-3 w-3" />}
                    </button>
                  )}
                </td>
              </tr>
            )})}
          </tbody>
        </table>
      </section>

      {/* Relationships section — create + delete inline; deep-link to the
          canvas designer for bulk edits. Every row reads from THIS table's
          perspective (this table on the left). */}
      <section className="rounded-lg border border-border bg-surface">
        <header className="flex items-center justify-between px-3 py-2 border-b border-border">
          <h2 className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">
            Relationships ({thisTableRels.length})
          </h2>
          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                setShowRelForm((v) => !v)
                setRelError(null)
              }}
              className="flex items-center gap-1 text-[11px] text-foreground hover:text-primary transition-colors"
            >
              <Plus className="h-3 w-3" />
              {showRelForm ? 'Cancel' : 'Add relationship'}
            </button>
            <button
              onClick={onOpenDesigner}
              className="text-[11px] text-primary hover:underline"
            >
              Open Database Designer →
            </button>
          </div>
        </header>

        {showRelForm && (
          <div className="px-3 py-3 bg-background/40 border-b border-border space-y-2">
            <div className="grid grid-cols-[180px_1fr_1fr_auto] gap-2 items-end">
              <div>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">
                  Cardinality
                </p>
                <select
                  value={relCardinality}
                  onChange={(e) => setRelCardinality(e.target.value as typeof relCardinality)}
                  className="w-full h-8 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                >
                  <option value="one_to_many">one-to-many (this has many)</option>
                  <option value="one_to_one">one-to-one</option>
                </select>
              </div>
              <div>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">
                  Related table
                </p>
                <select
                  value={relRelatedTableId}
                  onChange={(e) => setRelRelatedTableId(e.target.value)}
                  className="w-full h-8 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                >
                  <option value="">— select table —</option>
                  {otherTables.map((t) => (
                    <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                  ))}
                </select>
              </div>
              <div>
                <p className="text-[10px] uppercase tracking-widest text-muted-foreground mb-1">
                  FK column {relRelatedTableId ? `(on ${fkHolderName})` : ''}
                </p>
                <select
                  value={relFkFieldId}
                  onChange={(e) => setRelFkFieldId(e.target.value)}
                  disabled={!relRelatedTableId || fkCandidateFields.length === 0}
                  className="w-full h-8 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary disabled:opacity-50 disabled:cursor-not-allowed"
                >
                  <option value="">
                    {!relRelatedTableId
                      ? '— pick a related table first —'
                      : fkCandidateFields.length === 0
                        ? `— no candidate columns on ${fkHolderName} —`
                        : '— select FK column —'}
                  </option>
                  {fkCandidateFields.map((f) => (
                    <option key={f.id} value={f.id}>{f.name}</option>
                  ))}
                </select>
              </div>
              <Button
                size="sm"
                onClick={() => createRel.mutate()}
                disabled={!submitReady || createRel.isPending}
                isLoading={createRel.isPending}
              >
                Create
              </Button>
            </div>

            {/* Direction preview — shows the user exactly what will be written. */}
            {relRelatedTableId && (
              <p className="text-[11px] text-muted-foreground font-mono">
                {relCardinality === 'one_to_many' ? (
                  <>
                    <span className="text-foreground">{table.name}.id</span>
                    {' ← '}
                    <span className="text-info">
                      {relatedTableName}.{fkCandidateFields.find((f) => f.id === relFkFieldId)?.name ?? '?'}
                    </span>
                    {'  (FK on '}<span className="text-foreground">{relatedTableName}</span>{')'}
                  </>
                ) : (
                  <>
                    <span className="text-foreground">
                      {table.name}.{fkCandidateFields.find((f) => f.id === relFkFieldId)?.name ?? '?'}
                    </span>
                    {' → '}
                    <span className="text-info">{relatedTableName}.id</span>
                    {'  (FK on '}<span className="text-foreground">{table.name}</span>{')'}
                  </>
                )}
              </p>
            )}

            {relRelatedTableId && fkCandidateFields.length === 0 && (
              <p className="text-[11px] text-warning italic">
                {fkHolderName} has no candidate columns to hold the FK. Add a column to {fkHolderName} on its own schema page first, then come back here to declare the relationship.
              </p>
            )}
            {relError && (
              <p className="text-[11px] text-destructive flex items-center gap-1">
                <AlertCircle className="h-3 w-3" /> {relError}
              </p>
            )}
          </div>
        )}

        {thisTableRels.length === 0 ? (
          <p className="text-xs text-muted-foreground italic px-3 py-6 text-center">
            No relationships yet. Click <span className="text-foreground font-medium">Add relationship</span> to wire a foreign key between this table and another.
          </p>
        ) : (
          <table className="w-full text-xs">
            <thead className="bg-background">
              <tr>
                <th className="px-3 py-2 text-left font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border">From → To</th>
                <th className="px-3 py-2 text-left font-semibold uppercase tracking-wider text-[10px] text-muted-foreground border-b border-border w-32">Cardinality</th>
                <th className="px-3 py-2 border-b border-border w-12"></th>
              </tr>
            </thead>
            <tbody>
              {thisTableRels.map((r) => (
                <tr key={r.id} className="hover:bg-muted/20">
                  <td className="px-3 py-2 border-b border-border/40 font-mono text-foreground">
                    <span>{table.name}.{r.leftCol}</span>
                    {' → '}
                    <span className="text-info">{r.rightTableName}.{r.rightCol}</span>
                  </td>
                  <td className="px-3 py-2 border-b border-border/40 text-muted-foreground">
                    {r.cardinality === 'one_to_many'
                      ? 'one-to-many'
                      : r.cardinality === 'many_to_one'
                        ? 'many-to-one'
                        : 'one-to-one'}
                  </td>
                  <td className="px-3 py-2 border-b border-border/40 text-right">
                    <button
                      onClick={() => {
                        if (confirm(`Delete relationship ${table.name}.${r.leftCol} → ${r.rightTableName}.${r.rightCol}?\n\nThe FK column and its data stay intact — only the relationship definition is removed.`)) {
                          deleteRel.mutate(r.id)
                        }
                      }}
                      disabled={deleteRel.isPending}
                      className="inline-flex items-center justify-center h-6 w-6 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 disabled:opacity-30 transition-colors"
                      title="Delete relationship"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  )
}

// ── Table-health stats strip (Data tab) ───────────────────────────────────

function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`
}

function formatTimeAgo(iso: string | null): string {
  if (!iso) return 'never'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return 'never'
  const s = Math.floor((Date.now() - d.getTime()) / 1000)
  if (s < 60) return `${s}s ago`
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  return `${Math.floor(s / 86400)}d ago`
}

function TableStatsStrip({ tableId }: { tableId: string }) {
  const { data: stats, isLoading } = useQuery({
    queryKey: ['table-stats', tableId],
    queryFn: () => tablesApi.getStats(tableId),
    enabled: !!tableId,
    // Stats change as records mutate — keep the cache short so the panel
    // reflects reality without explicit invalidation everywhere.
    staleTime: 30_000,
  })

  if (isLoading || !stats) {
    return (
      <div className="px-3 py-2 rounded-md border border-border bg-card/50 text-[11px] text-muted-foreground shrink-0">
        Loading table stats…
      </div>
    )
  }
  if (!stats.available) {
    return (
      <div className="px-3 py-2 rounded-md border border-warning/40 bg-warning/5 text-[11px] text-warning shrink-0">
        Stats unavailable: {stats.reason ?? 'physical table not provisioned yet.'}
      </div>
    )
  }

  const healthStyles =
    stats.health === 'good'
      ? 'border-success/40 bg-success/5 text-success'
      : stats.health === 'warning'
      ? 'border-warning/40 bg-warning/5 text-warning'
      : 'border-destructive/40 bg-destructive/5 text-destructive'

  // Last vacuum is whichever of manual / auto is more recent.
  const v = stats.vacuum
  const lastVacuum = [v?.last_vacuum, v?.last_autovacuum].filter(Boolean).sort().reverse()[0] ?? null
  const lastAnalyze = [v?.last_analyze, v?.last_autoanalyze].filter(Boolean).sort().reverse()[0] ?? null

  // Tile renderer — compact pill with label + value.
  const Tile = ({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) => (
    <div className="flex flex-col gap-0.5 px-3 py-1.5 rounded-md border border-border bg-surface/50 min-w-[120px]" title={hint}>
      <p className="text-[9px] uppercase tracking-widest text-muted-foreground/70">{label}</p>
      <p className="text-xs font-semibold text-foreground tabular-nums">{value}</p>
    </div>
  )

  return (
    <div className="flex flex-col gap-2 shrink-0">
      <div className="flex items-center gap-2 flex-wrap">
        <span className={`text-[10px] uppercase tracking-widest px-2 py-1 rounded border ${healthStyles}`}>
          {stats.health === 'good' ? 'Healthy' : stats.health === 'warning' ? 'Needs attention' : 'Attention'}
        </span>
        <Tile label="Rows" value={(stats.row_count ?? 0).toLocaleString()} hint="Exact COUNT(*) at last refresh." />
        <Tile label="Total size" value={formatBytes(stats.size?.total_bytes ?? 0)} hint="Heap + indexes + toast." />
        <Tile label="Heap" value={formatBytes(stats.size?.heap_bytes ?? 0)} />
        <Tile label="Indexes" value={`${formatBytes(stats.size?.indexes_bytes ?? 0)} · ${stats.index_count ?? 0}`} hint={`${stats.index_count ?? 0} index(es).`} />
        {(stats.size?.toast_bytes ?? 0) > 0 && (
          <Tile label="TOAST" value={formatBytes(stats.size?.toast_bytes ?? 0)} hint="Out-of-line storage for large text/JSON values." />
        )}
        <Tile
          label="Bloat"
          value={`${stats.bloat?.dead_pct ?? 0}% · ${(stats.bloat?.dead_tuples ?? 0).toLocaleString()} dead`}
          hint="Dead tuples / total tuples. >20% suggests a VACUUM is overdue."
        />
        <Tile label="Last VACUUM" value={formatTimeAgo(lastVacuum)} hint={lastVacuum ?? 'never'} />
        <Tile label="Last ANALYZE" value={formatTimeAgo(lastAnalyze)} hint={lastAnalyze ?? 'never'} />
        {stats.scans && (stats.scans.sequential + stats.scans.index) > 0 && (
          <Tile
            label="Index use"
            value={stats.scans.index_use_pct != null ? `${stats.scans.index_use_pct}%` : '—'}
            hint={`${stats.scans.index.toLocaleString()} index scans vs ${stats.scans.sequential.toLocaleString()} sequential scans since last stats reset.`}
          />
        )}
      </div>
      {(stats.warnings ?? []).length > 0 && (
        <div className="px-3 py-1.5 rounded-md border border-warning/40 bg-warning/5 text-[11px] text-warning space-y-0.5">
          {stats.warnings!.map((w, i) => <p key={i}>• {w}</p>)}
        </div>
      )}
    </div>
  )
}

// ── Main page ─────────────────────────────────────────────────────────────────

/** True when the column's storage already says what it links to: a user /
 *  lookup / relation type, or a real foreign key (related_table_id on a
 *  text/uuid column). The Link panel then can't change the kind or target. */
function isNativeLinkType(field: Field, editType: string): boolean {
  if (editType === 'user' || editType === 'lookup' || editType === 'relation') return true
  return !!field.related_table_id && (editType === 'text' || editType === 'uuid')
}

/** The link the Edit Field modal is describing, combining the type's own
 *  pickers (lookup source / related table) with the Link panel's state. */
function effectiveEditLink(
  field: Field, editType: string, link: LinkPanelState, lookupId: string, relatedTableId: string,
): LinkPanelState {
  if (editType === 'user') return { ...link, kind: 'user' }
  if (editType === 'lookup') return { ...link, kind: 'lookup', lookupId }
  if (editType === 'relation') return { ...link, kind: 'table', tableId: relatedTableId }
  if (field.related_table_id && (editType === 'text' || editType === 'uuid')) {
    return { ...link, kind: 'table', tableId: field.related_table_id }
  }
  if (editType !== 'text' && editType !== 'uuid') return { ...link, kind: '' }
  return link
}

export function TablePage() {
  const { orgId, tableId } = useParams<{ orgId: string; tableId: string }>()
  // An org screen: no app in the URL. App-scoped pieces (lookups, forms,
  // integrations, the Data Grids link) use the app it acts as — the one whose
  // role grants table access (see OrgTablesWrapper).
  const appId = actingAppOf(useOrgTableAccess()) ?? undefined
  const navigate = useNavigate()
  const qc = useQueryClient()
  const { page, pageSize, setPage, setPageSize } = usePagination()


  // Field management
  const [showAddField, setShowAddField] = useState(false)
  const [fieldToDelete, setFieldToDelete] = useState<Field | null>(null)

  // PITAI-301: Schema edits are STAGED and applied only on Save. Inline edits
  // (rename/type/constraints) accumulate in `pendingEdits` (by field id) and
  // deletions in `pendingDeletes`; nothing hits the API until Save, which
  // pre-validates everything first, then applies each change with one retry.
  const [pendingEdits, setPendingEdits] = useState<Record<string, Partial<Field>>>({})
  const [pendingDeletes, setPendingDeletes] = useState<Set<string>>(new Set())
  // New columns staged via Add Field — created (not yet on the server) only on
  // Save. `payload` is the fieldsApi.create body; `preview` is the row we render.
  const [pendingAdds, setPendingAdds] = useState<Array<{ tempId: string; payload: Record<string, unknown>; preview: Field }>>([])
  const [schemaSaveError, setSchemaSaveError] = useState<string | null>(null)
  const [schemaSaving, setSchemaSaving] = useState(false)
  const schemaDirty = Object.keys(pendingEdits).length > 0 || pendingDeletes.size > 0 || pendingAdds.length > 0

  const stageFieldEdit = useCallback((fieldId: string, patch: Partial<Field>) => {
    setSchemaSaveError(null)
    if (isTempFieldId(fieldId)) {
      // Editing a not-yet-created column — update its preview + create payload.
      setPendingAdds((prev) => prev.map((a) => a.tempId === fieldId
        ? { ...a, preview: { ...a.preview, ...patch }, payload: { ...a.payload, ...patch } }
        : a))
      return
    }
    setPendingEdits((prev) => ({ ...prev, [fieldId]: { ...(prev[fieldId] ?? {}), ...patch } }))
  }, [])
  const toggleFieldDelete = useCallback((fieldId: string) => {
    setSchemaSaveError(null)
    if (isTempFieldId(fieldId)) {
      // Removing a staged new column just drops it from the add list.
      setPendingAdds((prev) => prev.filter((a) => a.tempId !== fieldId))
      return
    }
    setPendingDeletes((prev) => {
      const next = new Set(prev)
      if (next.has(fieldId)) next.delete(fieldId); else next.add(fieldId)
      return next
    })
  }, [])
  const stageAddField = useCallback((payload: Record<string, unknown>, preview: Field) => {
    setSchemaSaveError(null)
    setPendingAdds((prev) => [...prev, { tempId: preview.id, payload, preview }])
  }, [])
  const discardSchema = useCallback(() => {
    setPendingEdits({}); setPendingDeletes(new Set()); setPendingAdds([]); setSchemaSaveError(null)
  }, [])
  const [fieldToEdit, setFieldToEdit] = useState<Field | null>(null)
  const [editFieldName, setEditFieldName] = useState('')
  const [editFieldLabel, setEditFieldLabel] = useState('')
  const [editFieldType, setEditFieldType] = useState<string>('text')
  const [editFieldRequired, setEditFieldRequired] = useState(false)
  const [editFieldUnique, setEditFieldUnique] = useState(false)
  const [editFieldIndexed, setEditFieldIndexed] = useState(false)
  const [editFieldLookupId, setEditFieldLookupId] = useState('')
  const [editFieldAutoPopulate, setEditFieldAutoPopulate] = useState<AutoFillEntry[]>([])
  // Link settings for the field being edited (see LinkFieldPanel).
  const [editFieldLink, setEditFieldLink] = useState<LinkPanelState>({ kind: '', tableId: '', lookupId: '', displayField: '' })
  const [editFieldRelatedTableId, setEditFieldRelatedTableId] = useState('')
  const [editFieldLinkedFormId, setEditFieldLinkedFormId] = useState('')
  const [editFieldDefaultValue, setEditFieldDefaultValue] = useState('')
  const [editFieldFormula, setEditFieldFormula] = useState('')
  const [editFieldReadOnly, setEditFieldReadOnly] = useState(false)
  const [editFieldResultFormat, setEditFieldResultFormat] = useState('')
  const [editFieldUseBlob, setEditFieldUseBlob] = useState(false)
  const currentUserIdForPreview = useAuthStore((s) => s.user?.id) ?? null
  const [fieldType, setFieldType] = useState('text')
  const [useBlobStorage, setUseBlobStorage] = useState(false)
  const { data: appIntegrations = [] } = useQuery({
    queryKey: ['app-integrations', appId],
    queryFn: () => integrationsApi.list(appId!),
    enabled: !!appId,
  })
  const azureBlobConfigured = appIntegrations.some((i) => i.integration_type === 'azure_blob' && i.configured)
  const [isRequired, setIsRequired] = useState(false)
  const [isUnique, setIsUnique] = useState(false)
  const [isIndexed, setIsIndexed] = useState(false)
  const [isReadOnly, setIsReadOnly] = useState(false)
  const [seqPrefix, setSeqPrefix] = useState('')
  const [seqStart, setSeqStart] = useState('1')
  const [seqIncrement, setSeqIncrement] = useState('1')
  const [formulaExpr, setFormulaExpr] = useState('')
  const [formulaError, setFormulaError] = useState<string | null>(null)
  const [lookupId, setLookupId] = useState('')
  const [relatedTableId, setRelatedTableId] = useState('')
  const { register, handleSubmit, reset } = useForm<FieldForm>()

  // Form popup state
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string } | null>(null)

  // Grid state
  const [editingCell, setEditingCell] = useState<EditingCell | null>(null)
  const [editValue, setEditValue] = useState('')
  const editInputRef = useRef<HTMLInputElement | HTMLTextAreaElement>(null)
  // Top-level page mode: "schema" focuses on field management (default —
  // Tables are the schema surface; Data Grids are the data surface), and
  // "data" is a read-only preview of the underlying records.
  const [pageTab, setPageTab] = useState<'schema' | 'data'>('schema')

  // Cell whose full content is being shown in the expand-on-click popup.
  // Null when no popup. `save` is set only for plain-text editable cells —
  // pickers (relation/user/lookup), files, formulas, and read-only fields
  // open as view-only.
  const [viewCell, setViewCell] = useState<{ title: string; value: unknown; save?: (v: string) => void } | null>(null)
  const [colWidths, setColWidths] = useState<Record<string, number>>({})
  const resizingRef = useRef<{ fieldId: string; startX: number; startW: number } | null>(null)

  // Column visibility
  const [hiddenCols, setHiddenCols] = useState<Set<string>>(new Set())
  const hiddenColsInitialized = useRef(false)

  // Column order (field IDs in display order)
  const [colOrder, setColOrder] = useState<string[]>([])

  // Sensors for header column drag-to-reorder
  const headerDragSensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 5 } }))

  // Search / filter / sort
  const [globalSearch, setGlobalSearch] = useState('')
  const [colFilters, setColFilters] = useState<Record<string, string>>({})  // per-column filter inputs
  const [sortCol, setSortCol] = useState<string | null>(null)
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('asc')
  const [showFilterRow, setShowFilterRow] = useState(false)

  // Compute the single active filter to send to backend (first non-empty col filter, or global search)
  const activeFilter = Object.entries(colFilters).find(([, v]) => v.trim())
  const queryFilterCol = activeFilter?.[0] ?? undefined
  const queryFilterVal = activeFilter?.[1] ?? undefined
  const querySearch = !activeFilter && globalSearch.trim() ? globalSearch.trim() : undefined

  // View switcher
  const [viewType, setViewType] = useState<ViewType>('grid')

  // Record detail drawer
  const [drawerRecord, setDrawerRecord] = useState<TableRecord | null>(null)

  // Saved views
  const [showSaveView, setShowSaveView] = useState(false)
  const [saveViewName, setSaveViewName] = useState('')
  const [saveViewAsDefault, setSaveViewAsDefault] = useState(false)

  // Display name inline edit

  const [showImport, setShowImport] = useState(false)
  const [importFile, setImportFile] = useState<File | null>(null)
  const [importUniqueFields, setImportUniqueFields] = useState<Set<string>>(new Set())
  const [importError, setImportError] = useState<string | null>(null)
  const [importResult, setImportResult] = useState<{ created: number; updated: number } | null>(null)
  const importFileRef = useRef<HTMLInputElement>(null)

  const recordQueryKey = ['records', tableId, page, pageSize, queryFilterCol, queryFilterVal, querySearch, sortCol, sortDir]

  const { data: table } = useQuery({
    queryKey: ['table', tableId],
    queryFn: () => tablesApi.get(orgId!, tableId!),
    enabled: !!tableId,
  })

  // Schema fields with staged edits merged in + staged new columns appended,
  // for the Schema tab to render.
  const effectiveFields: Field[] = useMemo(
    () => [
      ...(table?.fields ?? []).map((f) => (pendingEdits[f.id] ? { ...f, ...pendingEdits[f.id] } as Field : f)),
      ...pendingAdds.map((a) => a.preview),
    ],
    [table?.fields, pendingEdits, pendingAdds],
  )

  // Pre-validate all staged schema changes before any write. Returns an error
  // string (and writes nothing) when invalid; null when safe to apply.
  const validateSchemaEdits = useCallback((): string | null => {
    const live = (table?.fields ?? [])
    const surviving = effectiveFields.filter((f) => !pendingDeletes.has(f.id))
    for (const f of surviving) {
      const nm = (f.name ?? '').trim()
      if (!nm) return 'Every column needs a name.'
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(nm)) {
        return `Invalid column name "${nm}". Use letters, numbers and underscores, and don't start with a number.`
      }
    }
    const names = surviving.map((f) => (f.name ?? '').trim().toLowerCase())
    const dup = names.find((n, i) => names.indexOf(n) !== i)
    if (dup) return `Duplicate column name "${dup}". Column names must be unique.`
    if (surviving.length === 0 && live.length > 0) return 'A table must keep at least one column.'
    return null
  }, [table?.fields, effectiveFields, pendingDeletes])

  // Apply `fn` once, retrying a single time on failure (per the agreed
  // retry-once behaviour). Throws if the retry also fails.
  const applyWithRetry = async <T,>(fn: () => Promise<T>): Promise<T> => {
    try {
      return await fn()
    } catch {
      return await fn()
    }
  }

  // Commit staged schema edits. Pre-validates first (writes nothing if
  // invalid). Then applies updates and deletes, each with one retry. On a
  // failure after retry, stops and keeps the not-yet-applied edits staged so
  // the user can fix the values and retry.
  const commitSchema = useCallback(async () => {
    const err = validateSchemaEdits()
    if (err) { setSchemaSaveError(err); return }
    setSchemaSaving(true)
    setSchemaSaveError(null)
    const remainingEdits = { ...pendingEdits }
    const remainingDeletes = new Set(pendingDeletes)
    let remainingAdds = [...pendingAdds]
    try {
      // New columns first, then edits, then deletes — each with one retry.
      for (const add of pendingAdds) {
        await applyWithRetry(() => fieldsApi.create(orgId!, tableId!, add.payload as Parameters<typeof fieldsApi.create>[2]))
        remainingAdds = remainingAdds.filter((a) => a.tempId !== add.tempId)
      }
      for (const [fid, patch] of Object.entries(pendingEdits)) {
        await applyWithRetry(() => fieldsApi.update(orgId!, tableId!, fid, patch as Parameters<typeof fieldsApi.update>[3]))
        delete remainingEdits[fid]
      }
      for (const fid of pendingDeletes) {
        await applyWithRetry(() => fieldsApi.delete(orgId!, tableId!, fid))
        remainingDeletes.delete(fid)
      }
      await qc.invalidateQueries({ queryKey: ['table', tableId] })
      await qc.invalidateQueries({ queryKey: ['fields', tableId] })
      await qc.invalidateQueries({ queryKey: ['tables', orgId] })
      await qc.invalidateQueries({ queryKey: ['designer-layout', orgId] })
      setPendingEdits({}); setPendingDeletes(new Set()); setPendingAdds([])
    } catch (e) {
      setPendingEdits(remainingEdits)
      setPendingDeletes(remainingDeletes)
      setPendingAdds(remainingAdds)
      const msg = (e as { message?: string })?.message ?? 'Save failed after a retry.'
      setSchemaSaveError(`${msg} Nothing further was changed — fix the values and click Save to retry.`)
      await qc.invalidateQueries({ queryKey: ['table', tableId] })
    } finally {
      setSchemaSaving(false)
    }
  }, [validateSchemaEdits, pendingEdits, pendingDeletes, pendingAdds, orgId, appId, tableId, qc])

  // Warn before leaving with unsaved schema edits (reload / close / nav).
  useEffect(() => {
    if (!schemaDirty) return
    const handler = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = '' }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [schemaDirty])

  const { data: appLookups = [] } = useQuery({
    queryKey: ['lookups', orgId, appId],
    queryFn: () => lookupsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 30_000,
  })

  const { data: tableList = [] } = useQuery({
    queryKey: ['tables', orgId, 'org'],
    queryFn: () => tablesApi.listOrg(orgId!),
    enabled: !!orgId,
    staleTime: 60_000,
  })

  const { data: appForms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  // Hide system fields by default on first load
  useEffect(() => {
    if (table && !hiddenColsInitialized.current) {
      hiddenColsInitialized.current = true
      const systemNames = table.fields.filter(f => f.is_system).map(f => f.name)
      if (systemNames.length) setHiddenCols(new Set(systemNames))
    }
  }, [table])

  // Initialize column order from the server's display_order ONCE on first load.
  // Re-running on every `table` refetch (which happens after every record edit
  // and other invalidations) would clobber whatever `loadSavedView` set, so a
  // saved view's `col_order` would silently revert to the server's order on
  // the next refetch. New/removed fields are still handled because the
  // `orderedFields` memo appends any field whose id isn't in `colOrder`.
  const colOrderInitialized = useRef(false)
  useEffect(() => {
    if (table && !colOrderInitialized.current) {
      colOrderInitialized.current = true
      setColOrder(table.fields.map(f => f.id))
    }
  }, [table])

  const { data: records } = useQuery<PaginatedResponse<TableRecord>>({
    queryKey: recordQueryKey,
    queryFn: () => tablesApi.listRecords(orgId!, tableId!, {
      page, page_size: pageSize,
      filter_col: queryFilterCol,
      filter_val: queryFilterVal,
      search: querySearch,
      sort_col: sortCol ?? undefined,
      sort_dir: sortDir,
    }),
    enabled: !!tableId,
  })

  const { data: savedViews = [] } = useQuery({
    queryKey: ['saved-views', tableId],
    queryFn: () => savedViewsApi.list(tableId!),
    enabled: !!tableId,
  })

  // Auto-load the default saved view on first mount. Once the user
  // changes filters / hides columns we DON'T keep reloading it, so the
  // ref guards against re-application on saved-views refetches.
  const defaultViewApplied = useRef(false)
  useEffect(() => {
    if (defaultViewApplied.current) return
    if (!table) return
    const def = savedViews.find((v) => v.is_default)
    if (!def) return
    defaultViewApplied.current = true
    loadSavedView(def.config as SavedViewConfig)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedViews, table])

  const createViewMutation = useMutation({
    mutationFn: (data: { name: string; config: SavedViewConfig; is_default?: boolean }) => savedViewsApi.create(tableId!, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['saved-views', tableId] })
      setShowSaveView(false)
      setSaveViewName('')
      setSaveViewAsDefault(false)
    },
  })

  const setDefaultViewMutation = useMutation({
    mutationFn: ({ viewId, is_default }: { viewId: string; is_default: boolean }) =>
      savedViewsApi.update(tableId!, viewId, { is_default }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['saved-views', tableId] }),
  })

  const deleteViewMutation = useMutation({
    mutationFn: (viewId: string) => savedViewsApi.delete(tableId!, viewId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['saved-views', tableId] }),
  })


  function loadSavedView(config: SavedViewConfig) {
    setViewType((config.view_type as ViewType) ?? 'grid')
    setColFilters(legacyFilterDict(config.filters))
    setSortCol(config.sort_col ?? null)
    setSortDir(config.sort_dir ?? 'asc')
    setHiddenCols(new Set(config.hidden_cols ?? []))
    if (config.col_order && config.col_order.length > 0) {
      setColOrder(config.col_order)
    }
    if (config.col_widths) {
      setColWidths(config.col_widths)
    }
    setPage(1)
  }

  function saveCurrentView() {
    if (!saveViewName.trim()) return
    createViewMutation.mutate({
      name: saveViewName.trim(),
      is_default: saveViewAsDefault,
      config: {
        view_type: viewType,
        filters: colFilters,
        sort_col: sortCol,
        sort_dir: sortDir,
        hidden_cols: Array.from(hiddenCols),
        col_order: colOrder,
        col_widths: colWidths,
      },
    })
  }

  // Add Field STAGES a new column (PITAI-301) — created only on Save with the
  // rest of the staged schema edits. Builds the create payload + a preview row.
  const stageAddFieldFromForm = (data: FieldForm) => {
    const payload: Record<string, unknown> = {
      name: data.name,
      field_type: fieldType,
      is_required: isRequired,
      is_unique: isUnique,
      is_indexed: isIndexed,
      is_readonly: isReadOnly,
      ...(fieldType === 'sequence' ? {
        sequence_config: {
          prefix: seqPrefix,
          start: Number.parseInt(seqStart, 10) || 1,
          increment: Number.parseInt(seqIncrement, 10) || 1,
        },
      } : {}),
      ...(fieldType === 'formula' ? { formula: formulaExpr } : {}),
      ...(fieldType === 'lookup' ? { formula: lookupId } : {}),
      ...(fieldType === 'relation' ? { related_table_id: relatedTableId } : {}),
      ...((fieldType === 'file' || fieldType === 'svg') ? { attachment_storage: useBlobStorage ? 'blob' : 'embedded' } : {}),
    }
    const preview = {
      id: `__new_${crypto.randomUUID()}`,
      table_id: tableId!,
      name: data.name,
      field_type: fieldType,
      is_required: isRequired,
      is_unique: isUnique,
      is_indexed: isIndexed,
      is_readonly: isReadOnly,
      is_system: false,
      is_primary_key: false,
      related_table_id: fieldType === 'relation' ? relatedTableId : null,
      display_order: 9999,
      // Mirror the payload's config keys so reopening the Edit Field modal on
      // this staged column seeds its form correctly (lookup/formula/storage).
      formula: fieldType === 'formula' ? formulaExpr : fieldType === 'lookup' ? lookupId : null,
      label: null,
      linked_form_id: null,
      default_value: null,
      attachment_storage: (fieldType === 'file' || fieldType === 'svg') ? (useBlobStorage ? 'blob' : 'embedded') : null,
      sequence_config: fieldType === 'sequence' ? {
        prefix: seqPrefix,
        start: Number.parseInt(seqStart, 10) || 1,
        increment: Number.parseInt(seqIncrement, 10) || 1,
      } : null,
    } as unknown as Field
    stageAddField(payload, preview)
    setShowAddField(false); reset(); setIsRequired(false); setIsUnique(false); setIsIndexed(false); setIsReadOnly(false); setFieldType('text'); setFormulaExpr(''); setFormulaError(null); setLookupId(''); setRelatedTableId(''); setSeqPrefix(''); setSeqStart('1'); setSeqIncrement('1'); setUseBlobStorage(false)
  }

  const deleteFieldMutation = useMutation({
    mutationFn: (fieldId: string) => fieldsApi.delete(orgId!, tableId!, fieldId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['table', tableId] })
      qc.invalidateQueries({ queryKey: ['tables', orgId] })
      qc.invalidateQueries({ queryKey: ['designer-layout', orgId] })
      setFieldToDelete(null)
    },
  })

  const [gridError, setGridError] = useState<string | null>(null)
  const updateRecordMutation = useMutation({
    mutationFn: ({ recordId, data }: { recordId: string; data: Record<string, unknown> }) => tablesApi.updateRecord(orgId!, tableId!, recordId, data),
  })

  const doUpdate = useCallback((recordId: string, data: Record<string, unknown>) => {
    updateRecordMutation.mutate({ recordId, data }, {
      onSuccess: (updatedRecord) => {
        // Patch the single row in cache so the row keeps its sort position.
        // Invalidating would refetch with the current sort and could move the
        // edited row around — confusing when the user only changed one cell.
        qc.setQueryData<PaginatedResponse<TableRecord>>(recordQueryKey, (old) => {
          if (!old) return old
          return {
            ...old,
            items: old.items.map((item) =>
              (item.id as string) === recordId ? { ...item, ...updatedRecord } : item,
            ),
          }
        })
        setGridError(null)
      },
      onError: (err: unknown) => {
        const e = err as { message?: string; fieldErrors?: Record<string, string> }
        const firstMsg = Object.values(e.fieldErrors ?? {})[0] ?? e.message ?? 'Failed to save.'
        setGridError(firstMsg)
      },
    })
  }, [updateRecordMutation, qc, recordQueryKey])

  const createRecordMutation = useMutation({
    mutationFn: (data: Record<string, unknown>) => tablesApi.createRecord(orgId!, tableId!, data),
    onSuccess: (newRecord) => {
      qc.invalidateQueries({ queryKey: recordQueryKey }).then(() => {
        const first = table?.fields.find(f => !f.is_system && !f.is_primary_key)
        if (first) {
          const id = (newRecord as Record<string, unknown>).id as string
          setEditingCell({ rowId: id, fieldName: first.name })
          setEditValue('')
          setTimeout(() => editInputRef.current?.focus(), 50)
        }
      })
    },
  })

  const deleteRecordMutation = useMutation({
    mutationFn: (recordId: string) => tablesApi.deleteRecord(orgId!, tableId!, recordId),
    onSuccess: () => qc.invalidateQueries({ queryKey: recordQueryKey }),
  })

  const [selectedRows, setSelectedRows] = useState<Set<string>>(new Set())
  const [showBulkEdit, setShowBulkEdit] = useState(false)
  const [bulkEditPairs, setBulkEditPairs] = useState<Array<{ fieldName: string; value: string }>>([{ fieldName: '', value: '' }])

  const toggleRow = useCallback((id: string) => {
    setSelectedRows(prev => {
      const next = new Set(prev)
      next.has(id) ? next.delete(id) : next.add(id)
      return next
    })
  }, [])

  const exportMutation = useMutation({
    mutationFn: () => tablesApi.exportExcel(orgId!, tableId!),
    onSuccess: (blob) => {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a'); a.href = url; a.download = `${table?.name ?? tableId}.xlsx`; a.click(); URL.revokeObjectURL(url)
    },
  })

  const importMutation = useMutation({
    mutationFn: () => tablesApi.importExcel(orgId!, tableId!, importFile!, Array.from(importUniqueFields)),
    onSuccess: (result) => {
      qc.invalidateQueries({ queryKey: recordQueryKey })
      setImportResult(result)
      setImportFile(null)
    },
    onError: () => setImportError('Import failed. Check that your file is a valid .xlsx and column names match table fields.'),
  })

  const handleExcelFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]; if (!file) return
    if (!file.name.endsWith('.xlsx') && !file.name.endsWith('.xls')) {
      setImportError('Please select an Excel file (.xlsx)')
      return
    }
    setImportFile(file)
    setImportError(null)
    setImportResult(null)
  }

  const toggleUniqueField = (name: string) => {
    setImportUniqueFields(prev => {
      const next = new Set(prev)
      next.has(name) ? next.delete(name) : next.add(name)
      return next
    })
  }

  // Editable fields list (for Tab navigation)
  const editableFields = (table?.fields ?? []).filter(f => !f.is_system && !f.is_primary_key)
  const recordItems = records?.items ?? []

  const allOnPageSelected = recordItems.length > 0 && recordItems.every(r => selectedRows.has(r.id as string))

  const toggleAllOnPage = useCallback(() => {
    setSelectedRows(prev => {
      const next = new Set(prev)
      if (allOnPageSelected) {
        recordItems.forEach(r => next.delete(r.id as string))
      } else {
        recordItems.forEach(r => next.add(r.id as string))
      }
      return next
    })
  }, [allOnPageSelected, recordItems])

  const bulkDeleteMutation = useMutation({
    mutationFn: (ids: string[]) => Promise.all(ids.map(id => tablesApi.deleteRecord(orgId!, tableId!, id))),
    onSuccess: () => {
      setSelectedRows(new Set())
      qc.invalidateQueries({ queryKey: recordQueryKey })
    },
  })

  const bulkEditMutation = useMutation({
    mutationFn: ({ ids, changes }: { ids: string[]; changes: Record<string, unknown> }) =>
      Promise.all(ids.map(id => tablesApi.updateRecord(orgId!, tableId!, id, changes))),
    onSuccess: () => {
      setSelectedRows(new Set())
      setShowBulkEdit(false)
      setBulkEditPairs([{ fieldName: '', value: '' }])
      qc.invalidateQueries({ queryKey: recordQueryKey })
    },
  })

  const handleSort = (fieldName: string) => {
    if (sortCol === fieldName) {
      if (sortDir === 'asc') { setSortDir('desc') }
      else { setSortCol(null); setSortDir('asc') }
    } else {
      setSortCol(fieldName); setSortDir('asc')
    }
    setPage(1)
  }

  // The Data tab is read-only — power users curate records via Data Grids
  // where the column overrides + saved views + bindings live. Cell edits,
  // delete, add-row, and import are all suppressed here. Read affordances
  // (search/filter/sort/column visibility) stay enabled as browsing aids.
  const dataReadOnly = true

  // Open the full Edit Field modal for a column, seeding its form from the
  // field. Single entry point used by the Schema tab's per-row Edit button and
  // the (currently read-only) Data-tab column header affordances.
  // "Open record" goes to the standard record page (record name, linked-to
  // chips, child tabs) rather than a side drawer.
  const openRecordPage = (r: TableRecord) => {
    if (orgId && tableId && r?.id) navigate(recordPagePath(orgId, null, tableId, String(r.id)))
  }

  const openFieldEditor = useCallback((f: Field) => {
    setFieldToEdit(f)
    setEditFieldName(f.name)
    setEditFieldLabel(f.label ?? '')
    setEditFieldType(f.field_type)
    setEditFieldRequired(f.is_required)
    setEditFieldUnique(f.is_unique)
    setEditFieldIndexed(f.is_indexed)
    setEditFieldLookupId(f.field_type === 'lookup' ? (f.formula ?? '') : '')
    setEditFieldRelatedTableId(f.field_type === 'relation' ? (f.related_table_id ?? '') : '')
    setEditFieldLinkedFormId(f.linked_form_id ?? '')
    setEditFieldDefaultValue(f.default_value ?? '')
    setEditFieldAutoPopulate(f.auto_populate ?? [])
    const li = linkOf(f)
    setEditFieldLink({
      kind: li?.kind ?? '',
      tableId: f.related_table_id ?? f.link_config?.table_id ?? '',
      lookupId: (f.field_type === 'lookup' ? f.formula : f.link_config?.lookup_id) ?? '',
      displayField: f.link_config?.display_field ?? '',
    })
    setEditFieldFormula(f.field_type === 'formula' ? (f.formula ?? '') : '')
    setEditFieldReadOnly(!!f.is_readonly)
    setEditFieldResultFormat(f.result_format ?? '')
    setEditFieldUseBlob(f.attachment_storage === 'blob')
  }, [])

  // Modal "Save Changes" STAGES the edit (PITAI-301) — same patch shape the
  // old direct-PATCH path built, but normalized: conditional keys that don't
  // apply to the chosen type are explicit null. The PATCH handler drops nulls
  // (exclude_none), so for existing fields this is wire-identical; for staged
  // adds the nulls scrub stale payload keys left by a type change (e.g.
  // related_table_id after relation → text).
  const stageFieldEditorSave = useCallback(() => {
    if (!fieldToEdit) return
    // What the column links to — the storage type when it says (user /
    // lookup / relation / a real FK), else the Link panel's choice — and the
    // link settings to store on the field.
    const link = effectiveEditLink(fieldToEdit, editFieldType, editFieldLink, editFieldLookupId, editFieldRelatedTableId)
    const nativeLink = isNativeLinkType(fieldToEdit, editFieldType)
    const linkConfig: Field['link_config'] = !link.kind ? null
      : nativeLink
        ? (link.kind === 'table' && link.displayField ? { display_field: link.displayField } : null)
        : {
            kind: link.kind,
            ...(link.kind === 'table' ? { table_id: link.tableId || null } : {}),
            ...(link.kind === 'lookup' ? { lookup_id: link.lookupId || null } : {}),
            ...(link.kind === 'table' && link.displayField ? { display_field: link.displayField } : {}),
          }
    // Fill entries follow the link (no per-entry `source`); dropped entirely
    // when the column no longer links to anything.
    const keptAutoPopulate = !link.kind ? [] : editFieldAutoPopulate
      .filter((r) => r.source_column && r.target_field_name)
      .filter((r) => link.kind !== 'user' || USER_SOURCE_COLUMNS.has(r.source_column))
      .map((r) => ({ source_column: r.source_column, target_field_name: r.target_field_name }))
    const patch: Partial<Field> = {
      label: editFieldLabel.trim() || null,
      ...(fieldToEdit.is_primary_key ? {} : {
        name: editFieldName.trim(),
        field_type: editFieldType as Field['field_type'],
        is_required: editFieldRequired,
        is_unique: editFieldUnique,
        is_indexed: editFieldIndexed,
        is_readonly: editFieldReadOnly,
        default_value: editFieldDefaultValue.trim() || null,
        formula: editFieldType === 'lookup' ? editFieldLookupId
          : editFieldType === 'formula' ? editFieldFormula.trim()
          : null,
        // Sent as the full current list (state is loaded from the field), so
        // null only when the author removed every entry — the server clears.
        auto_populate: keptAutoPopulate.length > 0 ? keptAutoPopulate : null,
        link_config: linkConfig,
        result_format: editFieldType === 'formula' ? (editFieldResultFormat || null) : null,
        related_table_id: editFieldType === 'relation' ? (editFieldRelatedTableId || null) : null,
        attachment_storage: (editFieldType === 'file' || editFieldType === 'svg') ? (editFieldUseBlob ? 'blob' : 'embedded') : null,
      }),
      linked_form_id: editFieldLinkedFormId || null,
    }
    stageFieldEdit(fieldToEdit.id, patch)
    setFieldToEdit(null)
  }, [fieldToEdit, editFieldLabel, editFieldName, editFieldType, editFieldRequired, editFieldUnique, editFieldIndexed, editFieldReadOnly, editFieldDefaultValue, editFieldLookupId, editFieldFormula, editFieldAutoPopulate, editFieldLink, editFieldResultFormat, editFieldRelatedTableId, editFieldUseBlob, editFieldLinkedFormId, stageFieldEdit])

  const startEdit = useCallback((rowId: string, field: Field, rawValue: unknown) => {
    if (dataReadOnly) {
      // Open the cell value in a view-only popup instead of editing inline.
      setViewCell({ title: field.label || field.name, value: rawValue })
      return
    }
    if (BOOLEAN_TYPES.has(field.field_type)) {
      doUpdate(rowId, { [field.name]: !rawValue })
      return
    }
    setEditingCell({ rowId, fieldName: field.name })
    setEditValue(valueForInput(rawValue, field.field_type))
    setTimeout(() => { editInputRef.current?.focus(); if (editInputRef.current instanceof HTMLInputElement) editInputRef.current.select() }, 0)
  }, [doUpdate])

  const commitEdit = useCallback((cell?: EditingCell, value?: string) => {
    const c = cell ?? editingCell; const v = value ?? editValue
    if (!c) return
    doUpdate(c.rowId, { [c.fieldName]: v })
    setEditingCell(null); setEditValue('')
  }, [editingCell, editValue, doUpdate])

  const cancelEdit = useCallback(() => { setEditingCell(null); setEditValue('') }, [])

  const navigateCell = useCallback((dir: 'next' | 'prev' | 'down', cell: EditingCell, value: string) => {
    const fIdx = editableFields.findIndex(f => f.name === cell.fieldName)
    const rIdx = recordItems.findIndex(r => (r.id as string) === cell.rowId)
    let nf = fIdx, nr = rIdx

    if (dir === 'next') { nf++; if (nf >= editableFields.length) { nf = 0; nr++ } }
    else if (dir === 'prev') { nf--; if (nf < 0) { nf = editableFields.length - 1; nr-- } }
    else nr++

    doUpdate(cell.rowId, { [cell.fieldName]: value })

    if (nr < 0 || nr >= recordItems.length || !editableFields[nf]) { setEditingCell(null); setEditValue(''); return }

    const nextField = editableFields[nf]
    const nextRecord = recordItems[nr]
    if (BOOLEAN_TYPES.has(nextField.field_type)) { setEditingCell(null); setEditValue(''); return }

    setEditingCell({ rowId: nextRecord.id as string, fieldName: nextField.name })
    setEditValue(valueForInput(nextRecord[nextField.name], nextField.field_type))
    setTimeout(() => { editInputRef.current?.focus(); if (editInputRef.current instanceof HTMLInputElement) editInputRef.current.select() }, 0)
  }, [editableFields, recordItems, doUpdate])

  const onResizeMouseDown = useCallback((e: React.MouseEvent, fieldId: string, w: number) => {
    e.preventDefault(); e.stopPropagation()
    resizingRef.current = { fieldId, startX: e.clientX, startW: w }
    const onMove = (mv: MouseEvent) => {
      const r = resizingRef.current
      if (!r) return
      const next = Math.max(80, r.startW + mv.clientX - r.startX)
      setColWidths(p => ({ ...p, [r.fieldId]: next }))
    }
    const onUp = () => { resizingRef.current = null; window.removeEventListener('mousemove', onMove); window.removeEventListener('mouseup', onUp) }
    window.addEventListener('mousemove', onMove); window.addEventListener('mouseup', onUp)
  }, [])

  const toggleCol = (name: string) => setHiddenCols(prev => { const next = new Set(prev); next.has(name) ? next.delete(name) : next.add(name); return next })

  const reorderMutation = useMutation({
    mutationFn: (fields: Field[]) =>
      Promise.all(fields.map((f, i) => fieldsApi.update(orgId!, tableId!, f.id, { display_order: i }))),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['table', tableId] }),
  })

  const handleReorder = useCallback((newFields: Field[]) => {
    setColOrder(newFields.map(f => f.id))
  }, [])

  const clearAllFilters = () => { setColFilters({}); setGlobalSearch(''); setSortCol(null); setSortDir('asc'); setPage(1) }
  const hasActiveFilters = Object.values(colFilters).some(v => v) || globalSearch || sortCol

  const orderedFields = useMemo(() => {
    if (!table) return []
    if (colOrder.length === 0) return table.fields
    // colOrder controls display order, but always append any field from the
    // server that isn't in colOrder — covers two cases:
    //   1) a saved view's col_order was persisted without system field IDs
    //      (older format), so id/created_by/created_on/… would vanish from
    //      the column picker entirely
    //   2) a new field was added to the table after the view was saved
    const fieldMap = new Map(table.fields.map(f => [f.id, f]))
    const seen = new Set<string>()
    const out: Field[] = []
    for (const id of colOrder) {
      const f = fieldMap.get(id)
      if (f) { out.push(f); seen.add(id) }
    }
    for (const f of table.fields) {
      if (!seen.has(f.id)) out.push(f)
    }
    return out
  }, [table, colOrder])

  const visibleFields = orderedFields.filter(f => !hiddenCols.has(f.name))

  if (!table) return null

  return (
    <AttachmentAppProvider value={appId}>
    <div className="flex flex-col h-full gap-3">
      <PageHeader
        title={table.name}
        description={table.description ?? undefined}
        actions={
          <div className="flex items-center gap-2">
            {/* Data Grids live in an app — none when acting as the org. */}
            {appId && (
              <Button
                size="sm"
                variant="outline"
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids`)}
                title="Configurable views of this table — pick columns, set per-grid labels, save filters, embed on Pages"
              >
                <Grid3x3 className="h-4 w-4" />Data Grids
              </Button>
            )}
            {/* Import + Export moved to Data Grids — the schema page is
                read-only for data and doesn't expose data-mutating actions. */}
            {table.share_subscription_id ? (
              <ReplicaBadge replica={table.replica} />
            ) : (
              <Button size="sm" onClick={() => setShowAddField(true)}>
                <Plus className="h-4 w-4" />Add Field
              </Button>
            )}
          </div>
        }
      />

      {/* Display name moved to DataGrid — each grid carries its own user-
          facing label (the grid name) so the table page stays focused on
          schema. Existing Table.display_name still flows through wherever
          tables are listed for backwards compatibility. */}

      {/* ── Page tabs: Schema / Data ────────────────────────────────────── */}
      <div className="flex items-center gap-1 border-b border-border shrink-0">
        {(['schema', 'data'] as const).map((t) => (
          <button
            key={t}
            onClick={() => setPageTab(t)}
            className={cn(
              'px-3 py-2 text-xs font-medium border-b-2 -mb-px transition-colors',
              pageTab === t
                ? 'border-primary text-primary'
                : 'border-transparent text-muted-foreground hover:text-foreground',
            )}
          >
            {t === 'schema' ? 'Schema' : 'Data'}
          </button>
        ))}
        <p className="ml-auto text-[11px] text-muted-foreground italic pr-2">
          {pageTab === 'schema'
            ? 'Manage columns, indexes, relationships, and constraints. Switch to Data Grids to configure record views.'
            : 'Read-only preview. For a curated, editable view, open a Data Grid.'}
        </p>
      </div>

      {/* ── Schema tab: DB-level column + relationship management ───────── */}
      {pageTab === 'schema' && (
        <>
          {/* Staged-changes bar — schema edits apply only on Save (PITAI-301). */}
          <div className="flex items-center gap-3 shrink-0">
            {table && (
              <label
                className="flex items-center gap-1.5 text-xs text-muted-foreground"
                title="The column that names a record — used for record-page titles, breadcrumbs and links to this table."
              >
                Title column
                <select
                  value={table.display_field ?? ''}
                  onChange={async (e) => {
                    await tablesApi.update(orgId!, table.id, { display_field: e.target.value })
                    qc.invalidateQueries({ queryKey: ['table', tableId] })
                    qc.invalidateQueries({ queryKey: ['record-label', table.id] })
                  }}
                  className="h-7 text-xs bg-surface border border-border rounded px-2 text-foreground"
                >
                  <option value="">Automatic</option>
                  {table.fields.filter((f) => !f.is_system && !f.is_primary_key).map((f) => (
                    <option key={f.id} value={f.name}>{f.label || f.name}</option>
                  ))}
                </select>
              </label>
            )}
            {schemaDirty
              ? (
                <span className="flex items-center gap-1.5 text-xs text-warning">
                  <span className="h-1.5 w-1.5 rounded-full bg-warning animate-pulse" />
                  Unsaved schema changes
                </span>
              )
              : <span className="text-[11px] text-muted-foreground">No unsaved changes.</span>}
            <div className="ml-auto flex items-center gap-2">
              <Button size="sm" variant="outline" disabled={!schemaDirty || schemaSaving} onClick={discardSchema}>
                Discard
              </Button>
              <Button size="sm" isLoading={schemaSaving} disabled={!schemaDirty || schemaSaving} onClick={commitSchema}>
                <Save className="h-3.5 w-3.5" />Save changes
              </Button>
            </div>
          </div>
          {schemaSaveError && (
            <div className="flex items-start gap-2 px-3 py-2 rounded-md border border-destructive/30 bg-destructive/5 text-xs text-destructive shrink-0">
              <AlertCircle className="h-4 w-4 shrink-0" />{schemaSaveError}
            </div>
          )}
          <SchemaTabPanel
            orgId={orgId!}
            appId={appId ?? ''}
            tableId={tableId!}
            table={table}
            fields={effectiveFields}
            pendingDeletes={pendingDeletes}
            onStageEdit={stageFieldEdit}
            onToggleDelete={toggleFieldDelete}
            onEditField={openFieldEditor}
            tablesById={tableList ?? []}
            onOpenDesigner={() => navigate(`/orgs/${orgId}/designer?table=${tableId}`)}
          />
        </>
      )}

      {/* ── Data tab: existing toolbar + grid (closed below before modals) ── */}
      {pageTab === 'data' && (<>
      {/* Read-only hint banner — directs power users to Data Grids for editing,
          curated views, and import. */}
      <div className="flex items-start gap-2 px-3 py-2 rounded-md border border-info/30 bg-info/5 text-xs text-info shrink-0">
        <Eye className="h-3.5 w-3.5 mt-0.5 shrink-0" />
        <span className="flex-1">
          <span className="font-medium">Read-only preview.</span> This is a quick peek at the table — to edit records, save views, import data, or customize columns,{' '}
          {appId ? (<>
            <button
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids`)}
              className="underline hover:no-underline font-medium"
            >
              open a Data Grid
            </button>
            {' '}backed by this table.
          </>) : <>create an app in this organization and add a Data Grid backed by this table.</>}
        </span>
      </div>
      <TableStatsStrip tableId={tableId!} />
      {/* ── Toolbar ─────────────────────────────────────────────────────── */}
      <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
        {/* Global search */}
        <div className="relative flex-1 max-w-xs min-w-[160px]">
          <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
          <input
            value={globalSearch}
            onChange={(e) => { setGlobalSearch(e.target.value); setColFilters({}); setPage(1) }}
            placeholder="Search all columns…"
            className="h-8 w-full pl-8 pr-8 text-xs bg-surface border border-border rounded-md text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          />
          {globalSearch && (
            <button onClick={() => { setGlobalSearch(''); setPage(1) }} className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        {/* Filter by column */}
        <button
          type="button"
          onClick={() => setShowFilterRow(v => !v)}
          title="Filter by column"
          className={cn(
            'flex items-center gap-1.5 h-8 px-2.5 text-xs rounded-md border transition-colors',
            showFilterRow || activeFilter
              ? 'border-primary/50 bg-primary/10 text-primary'
              : 'border-border bg-surface text-muted-foreground hover:text-foreground',
          )}
        >
          <Filter className="h-3.5 w-3.5" />
          Filter
          {activeFilter && (
            <span className="ml-0.5 text-[10px] font-semibold bg-warning/20 text-warning rounded px-1">1</span>
          )}
        </button>

        {/* Column picker */}
        <ColumnPicker fields={orderedFields} hidden={hiddenCols} onToggle={toggleCol} onReorder={handleReorder} />

        {/* Saved views removed from the Data tab — saving curated views
            (filters, sort, hidden cols, column widths) lives in Data Grids.
            Inline filters/sort/column-visibility below still work as a
            read-only browsing aid. */}

        {/* Sort chip */}
        {sortCol && (
          <div className="flex items-center gap-1 h-8 text-xs bg-primary/10 text-primary rounded-md px-2 border border-primary/20">
            {sortDir === 'asc' ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />}
            {sortCol}
            <button onClick={() => { setSortCol(null); setSortDir('asc') }} className="ml-0.5 hover:text-primary/60"><X className="h-3 w-3" /></button>
          </div>
        )}

        {/* Active filter chip */}
        {activeFilter && (
          <div className="flex items-center gap-1 h-8 text-xs bg-warning/10 text-warning rounded-md px-2 border border-warning/20 max-w-[160px]">
            <span className="truncate">{activeFilter[0]}: "{activeFilter[1]}"</span>
            <button onClick={() => { setColFilters({}); setPage(1) }} className="ml-0.5 shrink-0"><X className="h-3 w-3" /></button>
          </div>
        )}

        {/* Clear all */}
        {hasActiveFilters && (
          <button
            type="button"
            onClick={clearAllFilters}
            className="flex items-center gap-1 h-8 px-2.5 text-xs rounded-md border border-border bg-surface text-muted-foreground hover:text-foreground transition-colors"
          >
            <X className="h-3.5 w-3.5" />Clear
          </button>
        )}
      </div>

      {/* ── Non-grid views ───────────────────────────────────────────────── */}
      {viewType !== 'grid' && (
        <div className="flex-1 min-h-0 overflow-hidden">
          {viewType === 'gallery' && (
            <GalleryView
              records={recordItems}
              fields={table.fields}
              titleField={table.fields.find(f => !f.is_system && !f.is_primary_key)?.name ?? ''}
              onRecordClick={(r) => openRecordPage(r)}
            />
          )}
          {viewType === 'kanban' && (
            <KanbanView
              records={recordItems}
              titleField={table.fields.find(f => !f.is_system && !f.is_primary_key)}
              statusField={table.fields.find(f => f.name.toLowerCase().includes('status'))}
              onUpdate={(id, data) => doUpdate(id, data)}
              onCreate={(data) => createRecordMutation.mutate(data)}
            />
          )}
          {viewType === 'calendar' && (
            <CalendarView
              records={recordItems}
              dueDateField={table.fields.find(f => f.field_type === 'date' || f.field_type === 'datetime')}
              titleField={table.fields.find(f => !f.is_system && !f.is_primary_key)}
            />
          )}
          {viewType === 'timeline' && (
            <TimelineView
              records={recordItems}
              onRecordClick={(r) => openRecordPage(r as TableRecord)}
              titleField={table.fields.find(f => !f.is_system && !f.is_primary_key)}
              startDateField={table.fields.find(f => f.name.toLowerCase().includes('start') && (f.field_type === 'date' || f.field_type === 'datetime'))}
              dueDateField={table.fields.find(f => f.field_type === 'date' || f.field_type === 'datetime')}
            />
          )}
          {viewType === 'workload' && (
            <WorkloadView
              records={recordItems}
              assigneeField={table.fields.find(f => f.name.toLowerCase().includes('assign') || f.field_type === 'user')}
              dueDateField={table.fields.find(f => f.field_type === 'date' || f.field_type === 'datetime')}
              titleField={table.fields.find(f => !f.is_system && !f.is_primary_key)}
            />
          )}
          {viewType === 'mytasks' && tableId && (
            <MyTasksView
              orgId={orgId!}
              tableId={tableId}
              fields={table.fields}
              assigneeField={table.fields.find(f => f.name.toLowerCase().includes('assign') || f.field_type === 'user')}
              table={table}
            />
          )}
        </div>
      )}

      {/* ── Grid ─────────────────────────────────────────────────────────── */}
      {viewType === 'grid' && <>

      {gridError && (
        <div className="flex items-center gap-2 px-3 py-2 rounded bg-destructive/10 border border-destructive/30 text-sm text-destructive mb-2">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{gridError}</span>
          <button className="ml-auto" onClick={() => setGridError(null)}><X className="h-3.5 w-3.5" /></button>
        </div>
      )}

      <div className="flex-1 min-h-0 rounded-lg border border-border overflow-auto bg-card">
        {/* DndContext must live OUTSIDE <thead> — it injects accessibility
         *  <div>s as siblings of its children, which is invalid HTML inside
         *  a <thead>. SortableContext is a Provider only (no DOM), so it
         *  stays inside the row to scope the sortable items. */}
        <DndContext
          sensors={headerDragSensors}
          collisionDetection={closestCenter}
          onDragEnd={(event: DragEndEvent) => {
            const { active, over } = event
            if (over && active.id !== over.id) {
              // Indices must come from the same array that arrayMove operates
              // on, otherwise hidden columns between the two visible ones
              // shift the indices and arrayMove reorders the wrong items —
              // which previously meant the saved view captured an order that
              // didn't match what the user dragged.
              const oldIndex = orderedFields.findIndex(f => f.id === active.id)
              const newIndex = orderedFields.findIndex(f => f.id === over.id)
              if (oldIndex !== -1 && newIndex !== -1) {
                handleReorder(arrayMove(orderedFields, oldIndex, newIndex))
              }
            }
          }}
        >
        <table className="text-sm" style={{ tableLayout: 'fixed', width: 'max-content', minWidth: '100%' }}>
          <thead className="sticky top-0 z-10">
            {/* Column headers */}
            <SortableContext items={visibleFields.map(f => f.id)} strategy={horizontalListSortingStrategy}>
            <tr className="border-b border-border">
              {/* Checkbox column — hidden when the Data tab is read-only.
                  Bulk-select powers bulk-edit and bulk-delete, neither of
                  which is allowed here; use a DataGrid for that. */}
              {!dataReadOnly && (
                <th className="py-0 bg-muted/90 backdrop-blur-sm border-r border-border/40" style={{ width: 36, minWidth: 36 }}>
                  <div className="flex items-center justify-center h-full py-2">
                    <input
                      type="checkbox"
                      checked={allOnPageSelected}
                      onChange={toggleAllOnPage}
                      className="h-3.5 w-3.5 rounded accent-primary cursor-pointer"
                      title="Select all on this page"
                    />
                  </div>
                </th>
              )}
              {visibleFields.map((f) => {
                const w = colWidths[f.id] ?? 180
                const isSorted = sortCol === f.name
                return (
                  <SortableColumnHeader key={f.id} field={f} width={w}>
                    <div className="flex items-center gap-1.5 pl-5 pr-3 py-2 overflow-hidden" title={colHeaderTooltip(f)}>
                      {/* Type icon */}
                      <span className="text-muted-foreground/40 shrink-0">
                        <FieldTypeIcon type={f.field_type} />
                      </span>
                      {/* Sortable field name */}
                      <button
                        onClick={() => handleSort(f.name)}
                        className="flex items-center gap-1 min-w-0 flex-1 hover:text-foreground transition-colors group/sort"
                      >
                        <span className="truncate text-xs font-medium">{fieldLabel(f)}</span>
                        {isSorted
                          ? (sortDir === 'asc' ? <ArrowUp className="h-3 w-3 text-primary shrink-0" /> : <ArrowDown className="h-3 w-3 text-primary shrink-0" />)
                          : <ChevronsUpDown className="h-3 w-3 shrink-0 opacity-0 group-hover/sort:opacity-40" />
                        }
                      </button>
                      {/* Flags — shown as tiny dots, only when meaningful */}
                      {(f.is_required || f.is_primary_key) && (
                        <span className="h-1.5 w-1.5 rounded-full bg-primary/60 shrink-0" title="Required / Primary key" />
                      )}
                    </div>
                    {/* Schema-editing affordances (the Pencil "Attach form"
                        button and the ColumnMenu with Edit/Delete) — hidden
                        on the Data tab since it's read-only. Open the Schema
                        tab to manage columns. */}
                    {!dataReadOnly && f.is_primary_key ? (
                      <div className="absolute right-5 top-1/2 -translate-y-1/2">
                        <button
                          onClick={(e) => { e.stopPropagation(); openFieldEditor(f) }}
                          className="p-0.5 rounded text-muted-foreground/40 hover:text-foreground hover:bg-muted opacity-0 group-hover/col:opacity-100 transition-all"
                          title="Attach form"
                        >
                          <Pencil className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ) : !dataReadOnly && !f.is_system && (
                      <div className="absolute right-5 top-1/2 -translate-y-1/2">
                        <ColumnMenu
                          onEdit={() => openFieldEditor(f)}
                          onDelete={() => setFieldToDelete(f)}
                        />
                      </div>
                    )}
                    <div onMouseDown={(e) => onResizeMouseDown(e, f.id, w)}
                      className="absolute right-0 top-0 h-full w-1.5 cursor-col-resize group-hover/col:bg-primary/30 hover:!bg-primary/60 transition-colors" />
                  </SortableColumnHeader>
                )
              })}
              {visibleFields.length === 0 && (
                <th className="px-3 py-2 text-left font-medium text-muted-foreground bg-muted/90">
                  No fields yet — click "Add Field" to get started
                </th>
              )}
              {!dataReadOnly && <th className="sticky right-0 bg-muted/90 border-l border-border/40" style={{ width: 56, minWidth: 56 }} />}
            </tr>
            </SortableContext>

            {/* Filter row */}
            {showFilterRow && visibleFields.length > 0 && (
              <tr className="border-b border-border/50 bg-background/80">
                <td className="border-r border-border/40" style={{ width: 36, minWidth: 36 }} />
                {visibleFields.map((f) => {
                  const w = colWidths[f.id] ?? 180
                  const isActive = !!colFilters[f.name]
                  return (
                    <td key={f.id} style={{ width: w, minWidth: w, maxWidth: w }} className="px-1.5 py-1">
                      <div className="relative">
                        <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3 w-3 text-muted-foreground/40 pointer-events-none" />
                        <input
                          value={colFilters[f.name] ?? ''}
                          onChange={(e) => {
                            const val = e.target.value
                            // Only one column filter can be active at a time (backend limitation)
                            setColFilters(val ? { [f.name]: val } : {})
                            setGlobalSearch('')
                            setPage(1)
                          }}
                          placeholder={`Filter ${f.name}…`}
                          className={cn(
                            'h-6 w-full pl-6 pr-1 text-xs bg-transparent border rounded text-foreground placeholder:text-muted-foreground/50 focus:outline-none focus:ring-1 focus:ring-primary',
                            isActive ? 'border-warning/60 bg-warning/5' : 'border-border/60',
                          )}
                        />
                      </div>
                    </td>
                  )
                })}
                {!dataReadOnly && <td className="sticky right-0 bg-background border-l border-border/40" style={{ width: 56, minWidth: 56 }} />}
              </tr>
            )}
          </thead>

          <tbody>
            {recordItems.map((record) => {
              const rowId = record.id as string
              const isRowSelected = selectedRows.has(rowId)
              return (
              <tr key={rowId} className={cn('border-b border-border/50 hover:bg-muted/30 group/row', isRowSelected && 'bg-primary/5')}>
                {/* Row checkbox — hidden when read-only (no bulk actions) */}
                {!dataReadOnly && (
                  <td className="border-r border-border/40" style={{ width: 36, minWidth: 36 }}>
                    <div className="flex items-center justify-center py-1.5">
                      <input
                        type="checkbox"
                        checked={isRowSelected}
                        onChange={() => toggleRow(rowId)}
                        onClick={(e) => e.stopPropagation()}
                        className="h-3.5 w-3.5 rounded accent-primary cursor-pointer"
                      />
                    </div>
                  </td>
                )}
                {visibleFields.map((rawField) => {
                  // Link columns (link_config on a text/uuid column) render like
                  // native user / lookup / relation columns.
                  const f = asRenderedField(rawField)
                  const rowId = record.id as string
                  const isEditing = editingCell?.rowId === rowId && editingCell?.fieldName === f.name
                  // Role field-security: a field hidden for this role is masked
                  // (*****) and locked; a read-only field shows its value but
                  // can't be edited. Both block the inline editor.
                  const restrictedHidden = !!f.restricted_hidden
                  const editable = !f.is_system && !f.is_primary_key && !f.is_readonly && f.field_type !== 'sequence'
                    && !f.restricted_readonly && !restrictedHidden && !table.share_subscription_id
                  const isBool = BOOLEAN_TYPES.has(f.field_type)
                  const isTextarea = TEXTAREA_TYPES.has(f.field_type)
                  const isFormula = f.field_type === 'formula'
                  const isFile = f.field_type === 'file'
                  const isSvg = f.field_type === 'svg'
                  const isLookup = f.field_type === 'lookup' && !!f.formula
                  // created_by/updated_by are plain `text` columns holding a
                  // user id — still render them as a member (UserDisplay).
                  const isUser = f.field_type === 'user' || USER_ID_SYSTEM_COLUMNS.includes(f.name)
                  // Any FK column (carries related_table_id) renders as a Table
                  // Link — showing the raw record id is never useful. Covers
                  // both legacy `relation`-typed fields and the new physical
                  // FK columns (stored as uuid/text + related_table_id).
                  const isRelation = !!f.related_table_id
                  const rawValue = record[f.name]
                  const displayValue = formatDisplay(rawValue, f.field_type)
                  const w = colWidths[f.id] ?? 180

                  return (
                    <td key={f.id} style={{ width: w, minWidth: w, maxWidth: w }}
                      className={cn(
                        'px-3 py-1.5 text-foreground overflow-hidden whitespace-nowrap group/cell',
                        editable && !isEditing && !isBool && !isFormula && !isFile && !isSvg && 'cursor-pointer hover:bg-primary/5',
                        isEditing && 'p-0',
                        isFormula && 'bg-primary/3',
                      )}
                      onClick={() => editable && !isEditing && !isFormula && !isFile && !isSvg && startEdit(rowId, f, rawValue)}
                    >
                      {restrictedHidden ? (
                        <span className="block truncate text-muted-foreground text-sm" title="Hidden by your role's field permissions">
                          {rawValue == null || rawValue === '' ? <span className="text-muted-foreground/40">—</span> : '*****'}
                        </span>
                      ) : isFormula ? (
                        <div className="flex items-center gap-1 min-w-0">
                          <span
                            title={rawValue == null ? `Formula: ${f.formula ?? ''}` : undefined}
                            className={cn('flex-1 truncate min-w-0 text-primary/80', (rawValue == null || rawValue === '') && 'text-muted-foreground/30 italic text-xs')}
                          >
                            {rawValue != null && rawValue !== ''
                              ? (f.result_format ? formatDisplay(rawValue, f.result_format) : String(rawValue))
                              : '—'}
                          </span>
                          {rawValue != null && rawValue !== '' && (
                            <button
                              type="button"
                              onClick={(e) => { e.stopPropagation(); setViewCell({ title: fieldLabel(f), value: rawValue }) }}
                              className="opacity-0 group-hover/cell:opacity-100 text-muted-foreground hover:text-foreground shrink-0"
                              title="View full content"
                            >
                              <Maximize2 className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      ) : isFile && editable ? (
                        <FileCell
                          value={rawValue}
                          storageMode={f.attachment_storage}
                          onSave={(v) => doUpdate(rowId, { [f.name]: v || null })}
                        />
                      ) : isSvg && editable ? (
                        <SvgCell
                          value={rawValue}
                          storageMode={f.attachment_storage}
                          onSave={(v) => doUpdate(rowId, { [f.name]: v || null })}
                        />
                      ) : isLookup && editable && isEditing ? (
                        <LookupCell
                          value={rawValue}
                          lookupId={f.formula!}
                          onSave={(v) => { doUpdate(rowId, { [f.name]: v || null }); cancelEdit() }}
                          onBlur={() => cancelEdit()}
                        />
                      ) : isLookup ? (
                        <LookupDisplay value={rawValue} lookupId={f.formula!} />
                      ) : isUser && editable && isEditing ? (
                        <UserPickerCell
                          orgId={orgId!}
                          value={String(rawValue ?? '')}
                          autoFocus
                          onCommit={(id) => {
                            doUpdate(rowId, { [f.name]: id || null })
                            cancelEdit()
                          }}
                        />
                      ) : isUser ? (
                        <UserDisplay orgId={orgId!} userId={String(rawValue ?? '')} />
                      ) : isRelation && editable && isEditing ? (
                        <RelationPickerCell
                          orgId={orgId!}
                          relatedTableId={f.related_table_id!}
                          value={String(rawValue ?? '')}
                          autoFocus
                          onCommit={(id) => {
                            doUpdate(rowId, { [f.name]: id || null })
                            cancelEdit()
                          }}
                        />
                      ) : isRelation ? (
                        <RelationDisplay orgId={orgId!} relatedTableId={f.related_table_id!} recordId={String(rawValue ?? '')} />
                      ) : isBool && editable ? (
                        <BooleanCell value={!!rawValue} onChange={(v) => doUpdate(rowId, { [f.name]: v })} />
                      ) : isEditing ? (
                        isTextarea ? (
                          <textarea
                            ref={editInputRef as React.RefObject<HTMLTextAreaElement>}
                            value={editValue} rows={3}
                            onChange={(e) => setEditValue(e.target.value)}
                            onBlur={() => commitEdit()}
                            onKeyDown={(e) => {
                              if (e.key === 'Escape') { e.preventDefault(); cancelEdit() }
                              if (e.key === 'Tab') { e.preventDefault(); navigateCell(e.shiftKey ? 'prev' : 'next', editingCell!, editValue) }
                            }}
                            className="w-full px-3 py-1.5 bg-primary/10 border-0 outline-none ring-1 ring-inset ring-primary text-foreground text-sm resize-none"
                          />
                        ) : (
                          <input
                            ref={editInputRef as React.RefObject<HTMLInputElement>}
                            type={inputTypeFor(f.field_type)} value={editValue}
                            onChange={(e) => setEditValue(e.target.value)}
                            onBlur={() => commitEdit()}
                            onKeyDown={(e) => {
                              if (e.key === 'Enter') { e.preventDefault(); navigateCell('down', editingCell!, editValue) }
                              if (e.key === 'Escape') { e.preventDefault(); cancelEdit() }
                              if (e.key === 'Tab') { e.preventDefault(); navigateCell(e.shiftKey ? 'prev' : 'next', editingCell!, editValue) }
                            }}
                            className="w-full h-full px-3 py-1.5 bg-primary/10 border-0 outline-none ring-1 ring-inset ring-primary text-foreground text-sm"
                          />
                        )
                      ) : f.linked_form_id ? (
                        <button
                          onClick={(e) => { e.stopPropagation(); setFormPopup({ formId: f.linked_form_id!, recordId: record.id as string }) }}
                          className="text-accent hover:underline text-left w-full truncate text-sm"
                        >
                          {displayValue || <span className="italic text-xs text-muted-foreground">Open form…</span>}
                        </button>
                      ) : (
                        <div className="flex items-center gap-1 min-w-0">
                          <span className={cn('flex-1 truncate min-w-0', !displayValue && editable && !isBool && 'text-muted-foreground/40 italic text-xs')}>
                            {displayValue || (editable && !isBool ? 'empty' : '')}
                          </span>
                          {displayValue && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation()
                                setViewCell({
                                  title: fieldLabel(f),
                                  value: rawValue,
                                  save: editable && !isReadOnly
                                    ? (v) => doUpdate(rowId, { [f.name]: v || null })
                                    : undefined,
                                })
                              }}
                              className="opacity-0 group-hover/cell:opacity-100 text-muted-foreground hover:text-foreground shrink-0"
                              title={editable && !isReadOnly ? 'View / edit full content' : 'View full content'}
                            >
                              <Maximize2 className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      )}
                    </td>
                  )
                })}
                {/* Row actions column — the Open-record button opens a
                    drawer with edit affordances; hide the whole column on
                    the read-only Data tab. Curated record editing lives on
                    Data Grids (which expose their own row actions). */}
                {!dataReadOnly && (
                  <td className="sticky right-0 bg-background border-l border-border/40 group-hover/row:bg-muted/30" style={{ width: 56, minWidth: 56 }}>
                    <div className="flex items-center justify-center gap-0.5 py-1.5 opacity-0 group-hover/row:opacity-100 transition-all">
                      <button
                        onClick={(e) => { e.stopPropagation(); openRecordPage(record) }}
                        className="flex items-center justify-center h-6 w-6 text-muted-foreground/40 hover:text-primary transition-colors rounded"
                        title="Open record"
                      >
                        <Expand className="h-3 w-3" />
                      </button>
                      <button onClick={() => deleteRecordMutation.mutate(record.id as string)}
                        className="flex items-center justify-center h-6 w-6 text-muted-foreground/20 hover:text-destructive transition-colors rounded" title="Delete record">
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </td>
                )}
              </tr>
            )})}

            {/* Add row — hidden when read-only (use Data Grids to create) */}
            {!dataReadOnly && visibleFields.length > 0 && (
              <tr className="border-b border-border/30">
                <td colSpan={visibleFields.length + 2} className="px-3 py-1.5">
                  <button onClick={() => createRecordMutation.mutate({})} disabled={createRecordMutation.isPending}
                    className="flex items-center gap-1.5 text-xs text-muted-foreground/50 hover:text-muted-foreground transition-colors disabled:opacity-40">
                    <Plus className="h-3.5 w-3.5" />Add row
                  </button>
                </td>
              </tr>
            )}

            {!recordItems.length && visibleFields.length > 0 && (
              <tr>
                <td colSpan={visibleFields.length + (dataReadOnly ? 1 : 2)} className="px-3 py-10 text-center text-muted-foreground text-sm">
                  {(activeFilter || globalSearch)
                    ? 'No records match your search — try clearing filters'
                    : 'No records yet. Open a Data Grid to add some.'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
        </DndContext>
      </div>

      {/* ── Bulk action bar — only when read-only is off (always off today) */}
      {!dataReadOnly && selectedRows.size > 0 && (
        <div className="flex items-center gap-3 px-3 py-2 bg-surface border border-border rounded-lg shadow-lg text-sm shrink-0">
          <span className="text-foreground font-medium">{selectedRows.size} row{selectedRows.size !== 1 ? 's' : ''} selected</span>
          <button
            onClick={() => { setBulkEditPairs([{ fieldName: '', value: '' }]); setShowBulkEdit(true) }}
            className="flex items-center gap-1.5 px-3 py-1 rounded bg-primary text-primary-foreground text-xs font-medium hover:bg-primary/90 transition-colors"
          >
            <Pencil className="h-3.5 w-3.5" />Edit Rows
          </button>
          <button
            onClick={() => {
              if (confirm(`Delete ${selectedRows.size} record${selectedRows.size !== 1 ? 's' : ''}? This cannot be undone.`)) {
                bulkDeleteMutation.mutate([...selectedRows])
              }
            }}
            disabled={bulkDeleteMutation.isPending}
            className="flex items-center gap-1.5 px-3 py-1 rounded bg-destructive text-destructive-foreground text-xs font-medium hover:bg-destructive/90 disabled:opacity-50 transition-colors"
          >
            <Trash2 className="h-3.5 w-3.5" />
            {bulkDeleteMutation.isPending ? 'Deleting…' : `Delete ${selectedRows.size}`}
          </button>
          <button
            onClick={() => setSelectedRows(new Set())}
            className="text-xs text-muted-foreground hover:text-foreground transition-colors ml-auto"
          >
            Clear selection
          </button>
        </div>
      )}

      {/* ── Pagination ────────────────────────────────────────────────────── */}
      {records && records.total > 0 && (
        <div className="flex items-center justify-between px-1 py-1 text-sm text-muted-foreground shrink-0">
          <span>
            {records.total} record{records.total !== 1 ? 's' : ''}
            {(activeFilter || globalSearch) && ' (filtered)'}
            {' · '}showing {Math.min((page - 1) * pageSize + 1, records.total)}–{Math.min(page * pageSize, records.total)}
          </span>
          <div className="flex items-center gap-3">
            <div className="flex items-center gap-1.5">
              <span className="text-xs">Rows per page</span>
              <select value={pageSize} onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1) }}
                className="text-xs bg-surface border border-border rounded px-1.5 py-0.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary">
                {[25, 50, 100, 250].map(n => <option key={n} value={n}>{n}</option>)}
              </select>
            </div>
            <div className="flex items-center gap-1">
              {[{ label: '«', pg: 1, dis: page <= 1 }, { label: '‹', pg: page - 1, dis: page <= 1 }].map(b => (
                <button key={b.label} disabled={b.dis} onClick={() => setPage(b.pg)}
                  className="px-1.5 py-0.5 rounded text-xs border border-border disabled:opacity-30 hover:bg-muted/50 disabled:cursor-not-allowed transition-colors">{b.label}</button>
              ))}
              <span className="px-2 text-xs text-foreground">{page} / {Math.max(1, Math.ceil(records.total / pageSize))}</span>
              {[{ label: '›', pg: page + 1, dis: page >= Math.ceil(records.total / pageSize) }, { label: '»', pg: Math.ceil(records.total / pageSize), dis: page >= Math.ceil(records.total / pageSize) }].map(b => (
                <button key={b.label} disabled={b.dis} onClick={() => setPage(b.pg)}
                  className="px-1.5 py-0.5 rounded text-xs border border-border disabled:opacity-30 hover:bg-muted/50 disabled:cursor-not-allowed transition-colors">{b.label}</button>
              ))}
            </div>
          </div>
        </div>
      )}
      </>}


      {/* ── Modals ────────────────────────────────────────────────────────── */}
      {/* ── Record detail drawer ─────────────────────────────────────────── */}
      <RecordDetailDrawer
        record={drawerRecord}
        fields={table.fields}
        tableId={tableId!}
        onClose={() => setDrawerRecord(null)}
      />


      <Modal open={showImport} onClose={() => setShowImport(false)} title="Import Excel" size="lg">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">Upload an .xlsx file. The first row must be a header row with column names matching this table's fields. Unrecognized columns are ignored.</p>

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

              {importFile && (
                <div className="space-y-2">
                  <p className="text-sm font-medium text-foreground">Match &amp; update existing records by</p>
                  <p className="text-xs text-muted-foreground -mt-1">
                    Check the column(s) to use as the match key. If a row in your Excel file has the same value in the checked column as an existing record, that record will be <span className="text-blue-400">updated</span>. Rows with no match will be <span className="text-green-400">inserted</span>. Leave all unchecked to always insert new records.
                  </p>
                  <div className="rounded-md border border-border bg-card p-3 space-y-2 max-h-48 overflow-y-auto">
                    {(table?.fields ?? [])
                      .filter(f => !f.is_system && f.field_type !== 'formula')
                      .map(f => (
                        <label key={f.id} className="flex items-center gap-2.5 cursor-pointer group">
                          <input
                            type="checkbox"
                            checked={importUniqueFields.has(f.name)}
                            onChange={() => toggleUniqueField(f.name)}
                            className="accent-primary h-3.5 w-3.5"
                          />
                          <span className="text-sm text-foreground group-hover:text-primary transition-colors">{f.name}</span>
                          {f.is_unique && <span className="text-[10px] text-muted-foreground border border-border rounded px-1">unique</span>}
                        </label>
                      ))
                    }
                  </div>
                </div>
              )}
            </>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setShowImport(false)}>{importResult ? 'Close' : 'Cancel'}</Button>
            {!importResult && (
              <Button disabled={!importFile} isLoading={importMutation.isPending} onClick={() => importMutation.mutate()}>
                Import
              </Button>
            )}
          </div>
        </div>
      </Modal>
      </>)}
      {/* ── End data-tab wrapper ─────────────────────────────────────────── */}

      {/* Delete-column confirm — lives OUTSIDE the data-tab wrapper so it works
          on the Schema tab, where the per-column delete (trash) button is. */}
      <Modal open={!!fieldToDelete} onClose={() => setFieldToDelete(null)} title="Delete Field" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">Delete field <span className="font-semibold text-foreground">{fieldToDelete?.name}</span>? This drops the column and all its data. Cannot be undone.</p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setFieldToDelete(null)}>Cancel</Button>
            <Button variant="destructive" isLoading={deleteFieldMutation.isPending} onClick={() => fieldToDelete && deleteFieldMutation.mutate(fieldToDelete.id)}>Delete Field</Button>
          </div>
        </div>
      </Modal>

      {/* Validation Rules modal removed from TablePage — validation now lives
          in the Rules library, attached to grid columns / form fields /
          workflow branches. Access the Rules library from the sidebar or from
          a Data Grid viewer's "Rules" button. */}

      <Modal open={showAddField} onClose={() => { setShowAddField(false); reset(); setFormulaExpr(''); setFormulaError(null) }} title="Add Field" size="sm">
        <form onSubmit={handleSubmit(stageAddFieldFromForm)} className="space-y-4">
          <Input label="Field Name" placeholder="e.g. total_price" required {...register('name', { onChange: (e) => { e.target.value = e.target.value.replace(/ /g, '_') } })} />
          <Select label="Field Type" value={fieldType} onValueChange={(v) => { setFieldType(v); setFormulaError(null); setLookupId(''); setRelatedTableId('') }} groups={fieldTypeGroupsForMode(fieldType, 'create')} />

          {fieldType === 'relation' ? (
            <div className="space-y-2">
              <label className="text-sm font-medium text-foreground">Related Table</label>
              <p className="text-xs text-muted-foreground">Pick the table this field links to. The picker will search records by name.</p>
              <select
                value={relatedTableId}
                onChange={(e) => setRelatedTableId(e.target.value)}
                className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              >
                <option value="">— select a table —</option>
                {(tableList ?? []).filter((t) => t.id !== tableId).map((t) => (
                  <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                ))}
              </select>
            </div>
          ) : fieldType === 'lookup' ? (
            <div className="space-y-2">
              <label className="text-sm font-medium text-foreground">Lookup Source</label>
              {appLookups.length === 0 ? (
                <p className="text-xs text-muted-foreground">No lookups defined yet. Create one from the Lookups sidebar item first.</p>
              ) : (
                <select
                  value={lookupId}
                  onChange={(e) => setLookupId(e.target.value)}
                  className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                >
                  <option value="">— select a lookup —</option>
                  {appLookups.map((l) => (
                    <option key={l.id} value={l.id}>{l.name} ({l.lookup_type})</option>
                  ))}
                </select>
              )}
            </div>
          ) : fieldType === 'formula' ? (
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <label className="text-sm font-medium text-foreground">Formula Expression</label>
                <span className="text-[10px] text-muted-foreground">Use {'{field_name}'} to reference fields</span>
              </div>
              <textarea
                value={formulaExpr}
                onChange={(e) => { setFormulaExpr(e.target.value); setFormulaError(null) }}
                placeholder={`e.g. {price} * {quantity}\nIF({status} = "Done", "✓", "Pending")\nCONCAT({first_name}, " ", {last_name})`}
                rows={4}
                className={cn(
                  'w-full px-3 py-2 text-sm font-mono bg-surface border rounded-md text-foreground placeholder:text-muted-foreground/50 focus:outline-none focus:ring-1 resize-none',
                  formulaError ? 'border-destructive focus:ring-destructive' : 'border-border focus:ring-primary',
                )}
              />
              {formulaError && (
                <p className="text-xs text-destructive flex items-center gap-1">
                  <AlertCircle className="h-3 w-3 shrink-0" />{formulaError}
                </p>
              )}
              {/* Field chips */}
              {(table?.fields ?? []).filter(f => !f.is_primary_key && f.field_type !== 'formula').length > 0 && (
                <div className="space-y-1">
                  <p className="text-[10px] text-muted-foreground uppercase tracking-wider font-medium">Available fields</p>
                  <div className="flex flex-wrap gap-1">
                    {(table?.fields ?? []).filter(f => !f.is_primary_key && f.field_type !== 'formula').map(f => (
                      <button
                        key={f.id}
                        type="button"
                        onClick={() => setFormulaExpr(prev => prev + `{${f.name}}`)}
                        className="text-[11px] px-1.5 py-0.5 rounded bg-primary/10 text-primary hover:bg-primary/20 transition-colors font-mono"
                      >
                        {'{' + f.name + '}'}
                      </button>
                    ))}
                  </div>
                </div>
              )}
              {/* Function reference */}
              <details className="text-xs text-muted-foreground">
                <summary className="cursor-pointer hover:text-foreground select-none">Available functions</summary>
                <div className="mt-1.5 grid grid-cols-2 gap-x-4 gap-y-0.5 font-mono text-[11px] pl-2">
                  {['CONCAT(a, b, …)', 'UPPER(text)', 'LOWER(text)', 'LEFT(text, n)', 'LEN(text)', 'TRIM(text)',
                    'IF(cond, t, f)', 'AND(a, b)', 'OR(a, b)', 'ISBLANK(val)',
                    'ROUND(n, d)', 'ABS(n)', 'MAX(a, b)', 'MIN(a, b)',
                    'TODAY()', 'DAYS_BETWEEN(a, b)', 'YEAR(date)', 'MONTH(date)'].map(fn => (
                    <span key={fn} className="text-muted-foreground/70">{fn}</span>
                  ))}
                </div>
              </details>
            </div>
          ) : fieldType === 'sequence' ? (
            <div className="space-y-2 border border-border rounded-md p-3">
              <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Sequence Settings</p>
              <p className="text-[11px] text-muted-foreground">
                Each new record gets the next value automatically (e.g. <code className="font-mono">INV-1000</code>, <code className="font-mono">INV-1001</code>…). The counter is server-side so concurrent inserts don't collide.
              </p>
              <div className="grid grid-cols-3 gap-2">
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-0.5">Prefix</label>
                  <input
                    value={seqPrefix}
                    onChange={(e) => setSeqPrefix(e.target.value)}
                    placeholder="INV-"
                    className="w-full px-2 py-1.5 text-sm bg-surface border border-border rounded text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-0.5">Start at</label>
                  <input
                    type="number"
                    value={seqStart}
                    onChange={(e) => setSeqStart(e.target.value)}
                    className="w-full px-2 py-1.5 text-sm bg-surface border border-border rounded text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
                <div>
                  <label className="text-[11px] text-muted-foreground block mb-0.5">Increment by</label>
                  <input
                    type="number"
                    value={seqIncrement}
                    onChange={(e) => setSeqIncrement(e.target.value)}
                    className="w-full px-2 py-1.5 text-sm bg-surface border border-border rounded text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
              </div>
              <p className="text-[11px] text-muted-foreground">
                Preview: <code className="font-mono text-foreground">{seqPrefix}{Number.parseInt(seqStart, 10) || 1}</code>, <code className="font-mono text-foreground">{seqPrefix}{(Number.parseInt(seqStart, 10) || 1) + (Number.parseInt(seqIncrement, 10) || 1)}</code>, …
              </p>
              <div className="border-t border-border pt-2 space-y-2">
                <p className="text-[11px] font-medium text-muted-foreground uppercase tracking-wider">Constraints</p>
                <FieldCheckbox label="Unique" hint="No two records can share the same value" checked={isUnique} onChange={setIsUnique} />
                <FieldCheckbox label="Indexed" hint="Creates a DB index for faster lookups" checked={isIndexed} onChange={setIsIndexed} />
                <p className="text-[11px] text-muted-foreground italic">
                  Read-only is enforced automatically for sequence fields.
                </p>
              </div>
            </div>
          ) : (
            <div className="border border-border rounded-md p-3 space-y-3">
              <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Constraints</p>
              <FieldCheckbox label="Required" hint="This field must have a value" checked={isRequired} onChange={setIsRequired} />
              <FieldCheckbox label="Unique" hint="No two records can share the same value" checked={isUnique} onChange={setIsUnique} />
              <FieldCheckbox label="Indexed" hint="Creates a DB index for faster lookups" checked={isIndexed} onChange={setIsIndexed} />
              {(fieldType === 'file' || fieldType === 'svg') && (
                <div className="border-t border-border pt-2">
                  {azureBlobConfigured ? (
                    <FieldCheckbox
                      label="Store in Azure Blob"
                      hint="Upload files to blob storage and keep only a small reference in the database (instead of embedding the file). Existing values keep working."
                      checked={useBlobStorage}
                      onChange={setUseBlobStorage}
                    />
                  ) : (
                    <p className="text-[11px] text-muted-foreground italic">
                      Files are embedded in the database. To store them in blob storage, add the
                      Azure Blob integration under App Settings → Integrations.
                    </p>
                  )}
                </div>
              )}
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowAddField(false); reset(); setFormulaExpr(''); setFormulaError(null); setLookupId(''); setRelatedTableId('') }}>Cancel</Button>
            <Button type="submit" disabled={(fieldType === 'formula' && !formulaExpr.trim()) || (fieldType === 'lookup' && !lookupId) || (fieldType === 'relation' && !relatedTableId)}>
              Add column
            </Button>
          </div>
        </form>
      </Modal>

      {/* Edit Field modal */}
      <Modal
        open={!!fieldToEdit}
        onClose={() => setFieldToEdit(null)}
        title={`Edit Field${fieldToEdit ? `: ${fieldToEdit.label || fieldToEdit.name}` : ''}`}
        size="xl"
      >
        {fieldToEdit && (
          <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_280px] gap-4">
            {/* Left: Configuration (scrollable) */}
            <div className="space-y-4 overflow-y-auto pr-1 max-h-[calc(80vh-140px)]">
              <div>
                <label className="text-sm font-medium text-foreground block mb-1">
                  Label <span className="text-xs text-muted-foreground font-normal">(shown in UI and published app)</span>
                </label>
                <input
                  value={editFieldLabel}
                  onChange={(e) => setEditFieldLabel(e.target.value)}
                  placeholder={editFieldName || 'e.g. First Name'}
                  className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  autoFocus
                />
                <p className="text-xs text-muted-foreground mt-1">Leave blank to use the field name as-is.</p>
              </div>

              {!fieldToEdit.is_primary_key && (
                <div>
                  <label className="text-sm font-medium text-foreground block mb-1">
                    Field Name <span className="text-xs text-muted-foreground font-normal">(internal column name)</span>
                  </label>
                  <input
                    value={editFieldName}
                    onChange={(e) => setEditFieldName(e.target.value)}
                    className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  />
                </div>
              )}

              {!fieldToEdit.is_system && !fieldToEdit.is_primary_key && fieldToEdit.field_type !== 'formula' && fieldToEdit.field_type !== 'sequence' ? (
                <Select
                  label="Type"
                  value={editFieldType}
                  onValueChange={(v) => { setEditFieldType(v); if (v !== 'lookup') setEditFieldLookupId(''); if (v !== 'relation') setEditFieldRelatedTableId('') }}
                  groups={fieldTypeGroupsForMode(editFieldType, 'edit')}
                />
              ) : (
                <div>
                  <label className="text-sm font-medium text-muted-foreground block mb-1">Type</label>
                  <p className="text-sm text-foreground">{fieldToEdit.field_type}</p>
                </div>
              )}

              {editFieldType === 'relation' && (
                <div>
                  <label className="text-sm font-medium text-foreground block mb-1">Related Table</label>
                  <select
                    value={editFieldRelatedTableId}
                    onChange={(e) => setEditFieldRelatedTableId(e.target.value)}
                    className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                  >
                    <option value="">— select a table —</option>
                    {(tableList ?? []).filter((t) => t.id !== tableId).map((t) => (
                      <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                    ))}
                  </select>
                </div>
              )}

              {editFieldType === 'lookup' && (
                <div className="space-y-2">
                  <label className="text-sm font-medium text-foreground">Lookup Source</label>
                  {appLookups.length === 0 ? (
                    <p className="text-xs text-muted-foreground">No lookups defined yet. Create one from the Lookups sidebar item first.</p>
                  ) : (
                    <select
                      value={editFieldLookupId}
                      onChange={(e) => setEditFieldLookupId(e.target.value)}
                      className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                    >
                      <option value="">— select a lookup —</option>
                      {appLookups.map((l) => (
                        <option key={l.id} value={l.id}>{l.name} ({l.lookup_type})</option>
                      ))}
                    </select>
                  )}
                </div>
              )}

              {(['user', 'lookup', 'relation', 'text', 'uuid'] as string[]).includes(editFieldType)
                && !fieldToEdit.is_system && !fieldToEdit.is_primary_key && orgId && (
                <LinkFieldPanel
                  orgId={orgId}
                  fieldName={editFieldName.trim() || fieldToEdit.name}
                  tableFields={table?.fields ?? []}
                  tables={(tableList ?? []).filter((t) => t.id !== tableId)}
                  lookups={appLookups}
                  link={effectiveEditLink(fieldToEdit, editFieldType, editFieldLink, editFieldLookupId, editFieldRelatedTableId)}
                  onLinkChange={setEditFieldLink}
                  kindLocked={isNativeLinkType(fieldToEdit, editFieldType)}
                  targetLocked={isNativeLinkType(fieldToEdit, editFieldType)}
                  defaultValue={editFieldDefaultValue}
                  onDefaultValueChange={setEditFieldDefaultValue}
                  autoFill={editFieldAutoPopulate}
                  onAutoFillChange={setEditFieldAutoPopulate}
                />
              )}

              {editFieldType === 'formula' && (
                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <label className="text-sm font-medium text-foreground">Formula Expression</label>
                    <span className="text-[10px] text-muted-foreground">Use {'{field_name}'} to reference fields</span>
                  </div>
                  <textarea
                    value={editFieldFormula}
                    onChange={(e) => setEditFieldFormula(e.target.value)}
                    placeholder={`e.g. {price} * {quantity}\nIF({status} = "Done", "✓", "Pending")\nCONCAT({first_name}, " ", {last_name})`}
                    rows={4}
                    className="w-full px-3 py-2 text-sm font-mono bg-surface border border-border rounded-md text-foreground placeholder:text-muted-foreground/50 focus:outline-none focus:ring-1 focus:ring-primary resize-none"
                  />
                  <div>
                    <label className="text-xs font-medium text-muted-foreground block mb-1">Result type</label>
                    <select
                      value={editFieldResultFormat}
                      onChange={(e) => setEditFieldResultFormat(e.target.value)}
                      className="w-full px-3 py-2 text-sm bg-surface border border-border rounded-md text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                    >
                      <option value="">Plain text (default)</option>
                      <option value="number">Number (1,234.56)</option>
                      <option value="currency">Currency ($1,234.56)</option>
                      <option value="percent">Percent (12.34%)</option>
                      <option value="date">Date</option>
                      <option value="datetime">Date &amp; time</option>
                    </select>
                    <p className="text-[10px] text-muted-foreground mt-1">
                      The computed value is coerced to this type (e.g. a number or date) — so sorting, filtering and exports treat it correctly — and formatted accordingly in tables and reports.
                    </p>
                  </div>
                  {(table?.fields ?? []).filter((f) => !f.is_primary_key && f.field_type !== 'formula' && f.name !== (editFieldName.trim() || fieldToEdit.name)).length > 0 && (
                    <div className="space-y-1">
                      <p className="text-[10px] text-muted-foreground uppercase tracking-wider font-medium">Available fields</p>
                      <div className="flex flex-wrap gap-1">
                        {(table?.fields ?? []).filter((f) => !f.is_primary_key && f.field_type !== 'formula' && f.name !== (editFieldName.trim() || fieldToEdit.name)).map((f) => (
                          <button
                            key={f.id}
                            type="button"
                            onClick={() => setEditFieldFormula((prev) => prev + `{${f.name}}`)}
                            className="text-[11px] px-1.5 py-0.5 rounded bg-primary/10 text-primary hover:bg-primary/20 transition-colors font-mono"
                          >
                            {`{${f.name}}`}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {editFieldType !== 'formula' && editFieldType !== 'relation' && (
                <div className="border border-border rounded-md p-3 space-y-3">
                  <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">DB Constraints</p>
                  {editFieldType === 'sequence' ? (
                    <>
                      {/* Sequence values are always assigned by the DB, so
                       *  Required is redundant. Unique + Indexed remain
                       *  meaningful (e.g. invoice numbers usually want a
                       *  DB-unique constraint + an index for fast lookup). */}
                      <FieldCheckbox label="Unique" hint="No two records can share the same value (UNIQUE constraint)" checked={editFieldUnique} onChange={setEditFieldUnique} />
                      <FieldCheckbox label="Indexed" hint="Creates a DB index for faster lookups" checked={editFieldIndexed} onChange={setEditFieldIndexed} />
                    </>
                  ) : (
                    <>
                      <FieldCheckbox label="Required (NOT NULL)" hint="This column cannot be null" checked={editFieldRequired} onChange={setEditFieldRequired} />
                      <FieldCheckbox label="Unique" hint="No two records can share the same value (UNIQUE constraint)" checked={editFieldUnique} onChange={setEditFieldUnique} />
                      <FieldCheckbox label="Indexed" hint="Creates a DB index for faster lookups" checked={editFieldIndexed} onChange={setEditFieldIndexed} />
                      {(editFieldType === 'file' || editFieldType === 'svg') && (
                        azureBlobConfigured ? (
                          <FieldCheckbox
                            label="Store in Azure Blob"
                            hint="New uploads go to blob storage (a reference is stored instead of the file). Existing values keep working; switching modes doesn't rewrite them."
                            checked={editFieldUseBlob}
                            onChange={setEditFieldUseBlob}
                          />
                        ) : (
                          <p className="text-[11px] text-muted-foreground italic">
                            Add the Azure Blob integration (App Settings → Integrations) to store files in blob storage.
                          </p>
                        )
                      )}
                    </>
                  )}
                </div>
              )}

              {editFieldType === 'sequence' && fieldToEdit.sequence_config && (
                <div className="border border-border rounded-md p-3 space-y-1 bg-muted/20">
                  <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Sequence Settings</p>
                  <p className="text-[11px] text-muted-foreground">
                    Auto-numbered. Sequence settings are fixed after creation to keep counters consistent across records.
                  </p>
                  <dl className="text-xs grid grid-cols-3 gap-2 mt-1">
                    <div><dt className="text-muted-foreground">Prefix</dt><dd className="font-mono">{fieldToEdit.sequence_config.prefix || '(none)'}</dd></div>
                    <div><dt className="text-muted-foreground">Start</dt><dd className="font-mono">{fieldToEdit.sequence_config.start ?? 1}</dd></div>
                    <div><dt className="text-muted-foreground">Increment</dt><dd className="font-mono">{fieldToEdit.sequence_config.increment ?? 1}</dd></div>
                  </dl>
                </div>
              )}

              {/* Validation, linked forms and read-only behavior are managed
                  on the Rules library, DataGrid column overrides or Form field
                  settings. The one exception is the User field panel above:
                  default-to-me + name/email auto-fill are server-enforced on
                  every create path, so they live on the field itself. */}
            </div>

            {/* Right: live preview */}
            <div className="border-t lg:border-t-0 lg:border-l border-border lg:pl-4 pt-4 lg:pt-0 overflow-y-auto max-h-[calc(80vh-140px)]">
              {tableId && (
                <FieldPreview
                  tableId={tableId}
                  field={{
                    name: editFieldName.trim() || fieldToEdit.name,
                    label: editFieldLabel.trim() || null,
                    field_type: editFieldType,
                    default_value: editFieldDefaultValue || null,
                  }}
                  currentUserId={currentUserIdForPreview}
                  linkedFormName={editFieldLinkedFormId ? appForms.find((f) => f.id === editFieldLinkedFormId)?.name ?? null : null}
                  lookupId={editFieldType === 'lookup' ? editFieldLookupId || null : null}
                />
              )}
            </div>

            {/* Footer actions span both columns */}
            <div className="lg:col-span-2 flex items-center justify-end gap-2 pt-3 border-t border-border">
              <p className="text-[11px] text-muted-foreground mr-auto">
                Changes apply when you click "Save changes" on the Schema tab.
              </p>
              <Button variant="outline" onClick={() => setFieldToEdit(null)}>Cancel</Button>
              <Button
                onClick={stageFieldEditorSave}
                disabled={(!fieldToEdit.is_primary_key && !editFieldName.trim()) || (editFieldType === 'lookup' && !editFieldLookupId) || (editFieldType === 'relation' && !editFieldRelatedTableId) || (editFieldType === 'formula' && !editFieldFormula.trim())}
              >
                Save Changes
              </Button>
            </div>
          </div>
        )}
      </Modal>

      {formPopup && (
        <FormPopupModal
          formId={formPopup.formId}
          tableId={tableId!}
          recordId={formPopup.recordId}
          orgId={orgId!}
          appId={appId!}
          onClose={() => setFormPopup(null)}
          onSuccess={() => {
            qc.invalidateQueries({ queryKey: ['records', tableId] })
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
    </div>
    </AttachmentAppProvider>
  )
}

