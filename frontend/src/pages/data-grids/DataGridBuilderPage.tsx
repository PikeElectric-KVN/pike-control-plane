import { useEffect, useState, useMemo } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, Save, CheckCircle2, Grid3x3, GripVertical, Eye, EyeOff, ChevronRight, Pencil, PencilOff } from 'lucide-react'
import {
  DndContext, PointerSensor, useSensor, useSensors, closestCenter,
  type DragEndEvent,
} from '@dnd-kit/core'
import {
  SortableContext, verticalListSortingStrategy, useSortable, arrayMove,
} from '@dnd-kit/sortable'
import type { DraggableAttributes, DraggableSyntheticListeners } from '@dnd-kit/core'
import { CSS } from '@dnd-kit/utilities'
import { dataGridsApi, type ColumnOverride, type SaveMode } from '@/api/dataGrids'
import { tablesApi } from '@/api/tables'
import { fieldsApi } from '@/api/fields'
import { savedViewsApi } from '@/api/savedViews'
import { formsApi } from '@/api/forms'
import { lookupsApi } from '@/api/lookups'
import { designerApi } from '@/api/designer'
import { Input, Textarea } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { FIELD_TYPE_GROUPS } from '@/utils/constants'
import { FormulaRulePicker } from '@/components/rules/FormulaRulePicker'
import { RulesPicker } from '@/components/rules/RulesPicker'
import { ColumnMapEditor, LookupColumnMap, RelationColumnMap, type MapRow, type Opt } from '@/components/columns/ColumnMapEditor'
import { FieldFillsNote, LegacyMapLabel } from '@/components/columns/FieldFillsNote'
import { linkOf } from '@/utils/links'

// Per-column rules editor, split into two tabs: the formula-rule override
// (only relevant when the column's effective type is "formula") and the
// general column rules (validation/default/visibility/formula bound to this
// grid column). Replaces the previously-stacked pickers.
function ColumnRulesTabs({
  appId, scopeId, filterTableId, showFormulaTab,
}: {
  appId: string
  scopeId: string
  filterTableId: string | null
  showFormulaTab: boolean
}) {
  const [tab, setTab] = useState<'formula' | 'column'>(showFormulaTab ? 'formula' : 'column')
  // If the column stops being a formula column, don't strand the user on a
  // tab that's no longer shown.
  const active = (!showFormulaTab && tab === 'formula') ? 'column' : tab

  const TabButton = ({ id, label }: { id: 'formula' | 'column'; label: string }) => (
    <button
      type="button"
      onClick={() => setTab(id)}
      className={`px-2.5 py-1 text-[11px] font-medium border-b-2 -mb-px transition-colors ${
        active === id
          ? 'border-primary text-primary'
          : 'border-transparent text-muted-foreground hover:text-foreground'
      }`}
    >
      {label}
    </button>
  )

  return (
    <div className="mt-2 ml-7 rounded-md border border-border bg-card/50 px-3 py-2.5">
      <div className="flex items-center gap-1 border-b border-border mb-2.5">
        {showFormulaTab && <TabButton id="formula" label="Formula Rule" />}
        <TabButton id="column" label="Column Rules" />
      </div>

      {active === 'formula' && showFormulaTab && (
        <div className="flex items-center gap-2 text-xs py-1">
          <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
            Formula rule
          </label>
          <FormulaRulePicker appId={appId} scope="grid_column" scopeId={scopeId} />
        </div>
      )}

      {active === 'column' && (
        <div className="space-y-2">
          <RulesPicker
            appId={appId}
            scope="grid_column"
            scopeId={scopeId}
            filterTableId={filterTableId}
            title="Column rules"
          />
          <p className="text-[10px] text-muted-foreground/70">
            Rules attached here run when records load (default + formula) or save (validation). Define them once in the Rules library; the same predicate can also bind to form fields and workflow branches.
          </p>
        </div>
      )}
    </div>
  )
}

// Wraps one column row so it can be dragged to reorder. The grip (passed
// through to children as `handle`) is the drag handle — the rest of the row
// stays interactive (inputs/selects don't start a drag).
function SortableColumnRow({
  id,
  className,
  children,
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


// Form→grid mapping: source options are the linked form's fields (by their
// underlying table column name).
function FormColumnMap({
  orgId, appId, formId, targetOptions, value, onChange,
}: {
  orgId: string
  appId: string
  formId: string
  targetOptions: Opt[]
  value: MapRow[]
  onChange: (next: MapRow[]) => void
}) {
  const { data: form } = useQuery({
    queryKey: ['form', orgId, appId, formId],
    queryFn: () => formsApi.get(orgId, appId, formId),
    enabled: !!formId,
    staleTime: 60_000,
  })
  const { data: formFields = [] } = useQuery({
    queryKey: ['form-fields', formId],
    queryFn: () => formsApi.listFields(orgId, appId, formId),
    enabled: !!formId,
    staleTime: 60_000,
  })
  const { data: formTableFields = [] } = useQuery({
    queryKey: ['fields', form?.table_id],
    queryFn: () => fieldsApi.list(orgId, form!.table_id),
    enabled: !!form?.table_id,
  })
  const sourceOptions = useMemo<Opt[]>(() => {
    const byId = Object.fromEntries(formTableFields.map((f) => [f.id, f]))
    return formFields
      .map((ff) => {
        const fld = byId[ff.field_id]
        return fld ? { value: fld.name, label: ff.label || fld.label || fld.name } : null
      })
      .filter((o): o is Opt => !!o)
  }, [formFields, formTableFields])
  return (
    <ColumnMapEditor
      label="Column mapping (form → grid)"
      hint="When this form is saved, copy each form field's value into the chosen grid column."
      sourceOptions={sourceOptions}
      targetOptions={targetOptions}
      value={value}
      onChange={onChange}
    />
  )
}


// Read-only chips showing a column's schema constraints (required / unique /
// indexed) next to its name in the grid builder. Reflects the field metadata;
// editing constraints still happens on the table's Schema tab.
function FieldConstraintBadges({
  field,
}: {
  field: { is_required?: boolean; is_unique?: boolean; is_indexed?: boolean }
}) {
  const badges: { label: string; title: string; cls: string }[] = []
  if (field.is_required) badges.push({ label: 'Required', title: 'Required — must have a value', cls: 'border-warning/40 text-warning bg-warning/5' })
  if (field.is_unique) badges.push({ label: 'Unique', title: 'Unique — no two records can share the same value', cls: 'border-accent/40 text-accent bg-accent/5' })
  if (field.is_indexed) badges.push({ label: 'Indexed', title: 'Indexed — has a database index for faster lookups', cls: 'border-info/40 text-info bg-info/5' })
  if (badges.length === 0) return null
  return (
    <span className="flex flex-wrap gap-1 mt-0.5">
      {badges.map((b) => (
        <span
          key={b.label}
          title={b.title}
          className={`inline-block rounded border px-1 text-[9px] leading-tight ${b.cls}`}
        >
          {b.label}
        </span>
      ))}
    </span>
  )
}

export function DataGridBuilderPage() {
  const { orgId, appId, gridId } = useParams<{ orgId: string; appId: string; gridId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [defaultViewId, setDefaultViewId] = useState<string>('')
  const [isEditable, setIsEditable] = useState(true)
  const [saveMode, setSaveMode] = useState<SaveMode>('batch')
  // Both display options are opt-in, so both start off for a grid that hasn't
  // been saved yet — the same default the server applies.
  const [freezeFirstColumn, setFreezeFirstColumn] = useState(false)
  const [showTotalsRow, setShowTotalsRow] = useState(false)
  const [columnOverrides, setColumnOverrides] = useState<Record<string, ColumnOverride>>({})
  const [savedAt, setSavedAt] = useState<number | null>(null)
  // Columns whose Rules picker is currently expanded. Set of column names.
  const [expandedRulesCols, setExpandedRulesCols] = useState<Set<string>>(new Set())
  const toggleRulesExpanded = (colName: string) => {
    setExpandedRulesCols((prev) => {
      const next = new Set(prev)
      if (next.has(colName)) next.delete(colName)
      else next.add(colName)
      return next
    })
  }

  const { data: grid } = useQuery({
    queryKey: ['data-grid', gridId],
    queryFn: () => dataGridsApi.get(gridId!),
    enabled: !!gridId,
  })

  const { data: fields = [] } = useQuery({
    queryKey: ['fields', grid?.table_id],
    queryFn: () => fieldsApi.list(orgId!, grid!.table_id),
    enabled: !!grid?.table_id,
  })

  const { data: savedViews = [] } = useQuery({
    queryKey: ['saved-views', grid?.table_id],
    queryFn: () => savedViewsApi.list(grid!.table_id),
    enabled: !!grid?.table_id,
  })

  const { data: table } = useQuery({
    queryKey: ['table', grid?.table_id],
    queryFn: () => tablesApi.get(orgId!, grid!.table_id),
    enabled: !!grid?.table_id,
  })

  const { data: appForms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: appLookups = [] } = useQuery({
    queryKey: ['lookups', appId],
    queryFn: () => lookupsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // App tables — used as the "Related table" choices when a column is rendered
  // as a Table-Link but isn't itself a physical FK.
  const { data: appTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  // App relationships — auto-resolve the table a relation/Table-Link column
  // links to even when the field itself doesn't carry related_table_id (the FK
  // lives in table_relationships, keyed by from_field_id / to_field_id).
  const { data: appRelationships = [] } = useQuery({
    queryKey: ['relationships', orgId, appId],
    queryFn: () => designerApi.listRelationships(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })
  const relatedTableByFieldId = useMemo(() => {
    const m: Record<string, string> = {}
    for (const r of appRelationships) {
      // The FK field's "other side": from_field → to_table, to_field → from_table.
      if (r.from_field_id && r.to_table_id) m[r.from_field_id] = r.to_table_id
      if (r.to_field_id && r.from_table_id) m[r.to_field_id] = r.from_table_id
    }
    return m
  }, [appRelationships])
  const tableNameById = useMemo(
    () => Object.fromEntries(appTables.map((t) => [t.id, t.display_name || t.name])),
    [appTables],
  )

  useEffect(() => {
    if (!grid) return
    setName(grid.name)
    setDescription(grid.description ?? '')
    setDefaultViewId(grid.default_view_id ?? '')
    setIsEditable(grid.is_editable)
    setSaveMode(grid.save_mode ?? 'batch')
    setFreezeFirstColumn(grid.freeze_first_column ?? false)
    setShowTotalsRow(grid.show_totals_row ?? false)
    setColumnOverrides(grid.column_overrides ?? {})
  }, [grid])

  const updateMutation = useMutation({
    mutationFn: (data: Parameters<typeof dataGridsApi.update>[1]) => dataGridsApi.update(gridId!, data),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['data-grid', gridId] })
      qc.invalidateQueries({ queryKey: ['data-grids', appId] })
      setSavedAt(Date.now())
    },
  })

  const handleSave = () => {
    updateMutation.mutate({
      name: name.trim() || grid?.name,
      description: description || null,
      default_view_id: defaultViewId || null,
      column_overrides: columnOverrides,
      is_editable: isEditable,
      save_mode: saveMode,
      freeze_first_column: freezeFirstColumn,
      show_totals_row: showTotalsRow,
    })
  }

  const setOverride = (fieldName: string, patch: Partial<ColumnOverride>) => {
    setColumnOverrides((prev) => {
      const current = prev[fieldName] ?? {}
      const next = { ...current, ...patch }
      // If the user switched away from `lookup` / `multi_select` (both source
      // their dropdown options from a Lookup), drop the stale lookup_id so it
      // doesn't linger and resurface if they switch back later.
      if (next.field_type_override !== 'lookup' && next.field_type_override !== 'multi_select') {
        delete (next as { lookup_id?: string }).lookup_id
      }
      // Strip undefined/empty so backend doesn't store noise
      const cleaned: ColumnOverride = {}
      if (next.display_label) cleaned.display_label = next.display_label
      if (next.field_type_override) cleaned.field_type_override = next.field_type_override
      if (next.lookup_id) cleaned.lookup_id = next.lookup_id
      if (next.relation_display_field) cleaned.relation_display_field = next.relation_display_field
      // `auto` is the default — storing it would be noise, and omitting it
      // keeps existing grids on whatever inference decides.
      if (next.display_style && next.display_style !== 'auto') cleaned.display_style = next.display_style
      if (typeof next.width === 'number' && next.width > 0) cleaned.width = next.width
      if (next.hidden) cleaned.hidden = true
      if (next.read_only) cleaned.read_only = true
      if (typeof next.sort_order === 'number') cleaned.sort_order = next.sort_order
      // A lookup column and a linked form are mutually exclusive — a lookup
      // cell is an inline picker, a linked-form cell opens a form, and at
      // runtime the form would shadow the lookup. So a lookup column drops any
      // linked form, and only keeps its lookup→grid map; a non-lookup column
      // keeps its linked form + form→grid map. (PITAI-306)
      const isLookup = next.field_type_override === 'lookup'
      const isMultiSelect = next.field_type_override === 'multi_select'
      // A lookup OR multi-select column sources its dropdown from a Lookup and
      // can't also open a linked form (the form would shadow the picker at
      // runtime). Drop any linked form + its map for those.
      if (next.linked_form_id && !isLookup && !isMultiSelect) cleaned.linked_form_id = next.linked_form_id
      if (isLookup && next.lookup_field_map?.length) {
        cleaned.lookup_field_map = next.lookup_field_map
      }
      if (next.linked_form_id && !isLookup && !isMultiSelect && next.form_field_map?.length) {
        cleaned.form_field_map = next.form_field_map
      }
      // Relation/Table-Link "join" map — keep when the column is a relation
      // (FK) and not overridden to a different type.
      if (next.relation_field_map?.length && next.field_type_override !== 'lookup') {
        cleaned.relation_field_map = next.relation_field_map
      }
      // Target table for a Table-Link override on a non-FK column.
      if (next.relation_table_id && next.field_type_override === 'relation') {
        cleaned.relation_table_id = next.relation_table_id
      }
      const result = { ...prev }
      if (Object.keys(cleaned).length === 0) {
        delete result[fieldName]
      } else {
        result[fieldName] = cleaned
      }
      return result
    })
  }

  // A grid is a DISPLAY surface, so EVERY column is configurable here —
  // including the system / audit columns (id, created_by, created_on,
  // updated_by, updated_on). They show in the grid view by default, so the
  // user needs them in this list to hide / reorder / width them, and to apply
  // render overrides (e.g. created_by → 'user' to show the member name).
  // (Unlike Form Builder, which omits system fields since you don't enter
  // them — a grid can legitimately show them.)
  const configurableFields = useMemo(
    () => fields,
    [fields],
  )

  // Target columns for the column-mapping editors (PITAI-306) — every column
  // on this grid's table, by physical name.
  const gridColumnOptions = useMemo<Opt[]>(
    () => fields.map((f) => ({ value: f.name, label: f.label || f.name })),
    [fields],
  )

  // Sort by override.sort_order (if set) then by natural display order.
  const orderedFields = useMemo(() => {
    return [...configurableFields].sort((a, b) => {
      const ao = columnOverrides[a.name]?.sort_order
      const bo = columnOverrides[b.name]?.sort_order
      if (ao !== undefined && bo !== undefined) return ao - bo
      if (ao !== undefined) return -1
      if (bo !== undefined) return 1
      return 0
    })
  }, [configurableFields, columnOverrides])

  // Drag-to-reorder columns. A small activation distance lets clicks on the
  // grip's row controls (inputs/selects) still work without firing a drag.
  const sensors = useSensors(useSensor(PointerSensor, { activationConstraint: { distance: 4 } }))
  const handleColReorder = (event: DragEndEvent) => {
    const { active, over } = event
    if (!over || active.id === over.id) return
    const names = orderedFields.map((f) => f.name)
    const oldIndex = names.indexOf(String(active.id))
    const newIndex = names.indexOf(String(over.id))
    if (oldIndex < 0 || newIndex < 0) return
    // Persist the new order as sort_order on every column so orderedFields
    // re-sorts deterministically (and the grid view honours it once saved).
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

  return (
    <div className="flex flex-col h-full">
      <div className="flex items-center gap-3 mb-6">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="min-w-0">
          <h1 className="text-xl font-semibold text-foreground flex items-center gap-2">
            <Grid3x3 className="h-5 w-5 text-muted-foreground" />
            {grid?.name ?? 'Data Grid'}
          </h1>
          {table && <p className="text-sm text-muted-foreground mt-0.5">Backed by <span className="font-mono">{table.display_name || table.name}</span></p>}
        </div>
        <Badge variant="secondary" className="ml-2">data grid</Badge>
        <div className="ml-auto flex items-center gap-2">
          {justSaved && (
            <span className="flex items-center gap-1 text-xs text-success">
              <CheckCircle2 className="h-3.5 w-3.5" />
              Saved
            </span>
          )}
          <button
            onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${gridId}`)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-border text-sm text-foreground hover:bg-muted/50 transition-colors"
          >
            <Eye className="h-3.5 w-3.5" />
            View
          </button>
          <button
            onClick={handleSave}
            disabled={updateMutation.isPending}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50 text-sm font-medium transition-colors"
          >
            <Save className="h-3.5 w-3.5" />
            Save
          </button>
        </div>
      </div>

      <div className="grid grid-cols-[300px_1fr] gap-6 flex-1 min-h-0">
        {/* Left: meta */}
        <div className="flex flex-col gap-3 overflow-y-auto">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Grid Meta</p>
          <Input label="Name" value={name} onChange={(e) => setName(e.target.value)} />
          <Textarea
            label="Description"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="What this grid is for and who uses it."
            rows={3}
          />
          <div>
            <p className="text-xs text-foreground mb-1">Default Saved View</p>
            <select
              value={defaultViewId}
              onChange={(e) => setDefaultViewId(e.target.value)}
              className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm"
            >
              <option value="">— Use table's default view —</option>
              {savedViews.map((v) => (
                <option key={v.id} value={v.id}>{v.name}{v.is_default ? ' (table default)' : ''}</option>
              ))}
            </select>
            <p className="text-[11px] text-muted-foreground mt-1">
              Determines filters / sort / hidden columns when this grid is opened with no explicit view override.
            </p>
          </div>
          <label className="flex items-center gap-2 text-sm text-foreground cursor-pointer mt-2">
            <input
              type="checkbox"
              checked={!isEditable}
              onChange={(e) => setIsEditable(!e.target.checked)}
              className="h-4 w-4 rounded accent-primary"
            />
            <span>Read only</span>
          </label>
          <p className="text-[11px] text-muted-foreground -mt-2">
            Check to make this grid a read-only listing (no cell edits, no add / delete) — useful for dashboards and shared views. Unchecked by default.
          </p>

          {/* Display options. Both are off on every grid until someone asks
              for them: the pinned column only earns its keep once the grid is
              wide enough to scroll, and the totals band covers the page on
              screen rather than the whole table, so it has to be a decision
              rather than a default. */}
          <div className="pt-2 border-t border-border space-y-2">
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Display</p>
            <label className="flex items-center gap-2 text-sm text-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={freezeFirstColumn}
                onChange={(e) => setFreezeFirstColumn(e.target.checked)}
                className="h-4 w-4 rounded accent-primary"
              />
              <span>Freeze first column</span>
            </label>
            <p className="text-[11px] text-muted-foreground -mt-1">
              Pins the first column (and the checkbox / open gutters) so a row stays identifiable while the grid scrolls sideways. Pinned cells get an opaque background, which mutes the row tints there.
            </p>
            <label className="flex items-center gap-2 text-sm text-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={showTotalsRow}
                onChange={(e) => setShowTotalsRow(e.target.checked)}
                className="h-4 w-4 rounded accent-primary"
              />
              <span>Totals row</span>
            </label>
            <p className="text-[11px] text-muted-foreground -mt-1">
              Adds a band under the rows where each numeric column can show a sum, average or count — clicked on per column by whoever is using the grid, and saved with their view. Figures cover the page on screen, not the whole table.
            </p>
          </div>

          {isEditable && (
            <div className="pt-2 border-t border-border">
              <p className="text-xs text-foreground mb-1">Save mode</p>
              <select
                value={saveMode}
                onChange={(e) => setSaveMode(e.target.value as SaveMode)}
                className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm focus:outline-none focus:ring-1 focus:ring-primary"
              >
                <option value="cell">Per cell — commit every edit immediately</option>
                <option value="row">Per row — commit when leaving the row</option>
                <option value="batch">Batch — explicit Save all in toolbar</option>
              </select>
              <p className="text-[11px] text-muted-foreground mt-1">
                {saveMode === 'cell' && 'Each cell change is its own request. Best for sporadic edits.'}
                {saveMode === 'row' && 'Edits across one row are batched into one PATCH on row exit. Best when fields depend on each other.'}
                {saveMode === 'batch' && 'No auto-commit — users review N pending changes and click Save all. Best for bulk entry.'}
              </p>
            </div>
          )}
        </div>

        {/* Right: columns */}
        <div className="flex flex-col gap-3 min-h-0">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Columns</p>
          <p className="text-[11px] text-muted-foreground">
            Override how each column appears in this grid. Defaults shown when left blank.
          </p>
          <div className="rounded-lg border border-border overflow-hidden flex flex-col min-h-0 flex-1">
            <div className="grid grid-cols-[20px_minmax(120px,1.2fr)_minmax(120px,1.2fr)_minmax(120px,1fr)_80px_minmax(120px,1fr)_84px] gap-2 px-3 py-2 bg-surface text-[11px] uppercase tracking-widest text-muted-foreground border-b border-border shrink-0">
              <div></div>
              <div>Column</div>
              <div>Display label</div>
              <div>Render as (override)</div>
              <div>Width</div>
              <div>Linked form</div>
              <div></div>
            </div>
            <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={handleColReorder}>
            <SortableContext items={orderedFields.map((f) => f.name)} strategy={verticalListSortingStrategy}>
            <div className="divide-y divide-border overflow-y-auto min-h-0 flex-1">
              {orderedFields.map((f) => {
                const ov = columnOverrides[f.name] ?? {}
                const hidden = ov.hidden ?? false
                const readOnly = ov.read_only ?? false
                const expanded = expandedRulesCols.has(f.name)
                const isLookupOverride = ov.field_type_override === 'lookup'
                // Multi-select renders a multi-pick dropdown that, like a single
                // lookup, sources its options from a bound Lookup.
                const isMultiSelectOverride = ov.field_type_override === 'multi_select'
                const lookupMissing = (isLookupOverride || isMultiSelectOverride) && !ov.lookup_id
                // Formula override drives off rule_bindings (not a column
                // override prop), since the binding is what the backend
                // record loader picks up via _get_formula_fields.
                const isFormulaOverride = ov.field_type_override === 'formula' || f.field_type === 'formula'
                // A relation/Table-Link column (FK) — renders as a record
                // picker. Offer a "Display column" choice for which parent
                // field to show. Active when the column is a FK and isn't
                // overridden to a non-relation type.
                const isRelationOverride = ov.field_type_override === 'relation'
                // The table this Table-Link links to, auto-resolved from the
                // column's relation: the field's own related_table_id, else the
                // table_relationships entry keyed by this field's id. Falls back
                // to an explicitly-picked relation_table_id only when there's no
                // established relation at all.
                const autoRelatedTableId = f.related_table_id ?? relatedTableByFieldId[f.id] ?? null
                const effectiveRelatedTableId = autoRelatedTableId ?? ov.relation_table_id ?? null
                // A relation/Table-Link column: a FK (auto-resolved) shown by
                // default, or a column explicitly overridden to relation.
                const isRelationCol = !!effectiveRelatedTableId
                  && (ov.field_type_override === 'relation' || !ov.field_type_override)
                const canExpand = true
                return (
                  <SortableColumnRow
                    key={f.id}
                    id={f.name}
                    className={`px-3 py-2 ${hidden ? 'opacity-50' : ''}`}
                  >
                    {(handle) => (
                    <>
                    <div className="grid grid-cols-[20px_minmax(120px,1.2fr)_minmax(120px,1.2fr)_minmax(120px,1fr)_80px_minmax(120px,1fr)_84px] gap-2 items-center text-xs">
                      <button
                        type="button"
                        {...handle.attributes}
                        {...handle.listeners}
                        className="flex items-center justify-center cursor-grab active:cursor-grabbing touch-none text-muted-foreground/40 hover:text-muted-foreground"
                        title="Drag to reorder column"
                        aria-label={`Drag to reorder ${f.label || f.name}`}
                      >
                        <GripVertical className="h-3.5 w-3.5" />
                      </button>
                      {/* Click the column name to expand/collapse its config. */}
                      {canExpand ? (
                        <button
                          type="button"
                          onClick={() => toggleRulesExpanded(f.name)}
                          className="min-w-0 flex items-center gap-1 text-left group"
                          title={expanded ? 'Collapse column configuration' : 'Expand column configuration'}
                        >
                          <ChevronRight className={`h-3 w-3 shrink-0 text-muted-foreground transition-transform ${expanded ? 'rotate-90' : ''}`} />
                          <span className="min-w-0">
                            <span className="block font-medium truncate group-hover:text-primary">{f.label || f.name}</span>
                            <span className="block text-[10px] text-muted-foreground">{f.field_type}</span>
                            <FieldConstraintBadges field={f} />
                          </span>
                        </button>
                      ) : (
                        <div className="min-w-0 flex items-center gap-1 pl-4">
                          <span className="min-w-0">
                            <span className="block font-medium truncate">{f.label || f.name}</span>
                            <span className="block text-[10px] text-muted-foreground">{f.field_type}</span>
                            <FieldConstraintBadges field={f} />
                          </span>
                        </div>
                      )}
                      <input
                        value={ov.display_label ?? ''}
                        onChange={(e) => setOverride(f.name, { display_label: e.target.value })}
                        placeholder={f.label || f.name}
                        className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                      />
                      <select
                        value={ov.field_type_override ?? ''}
                        onChange={(e) => setOverride(f.name, { field_type_override: e.target.value || undefined })}
                        className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground"
                      >
                        <option value="">— default ({f.field_type}) —</option>
                        {FIELD_TYPE_GROUPS.map((group) => (
                          <optgroup key={group.label} label={group.label}>
                            {group.options.map((t) => (
                              <option key={t.value} value={t.value}>{t.label}</option>
                            ))}
                          </optgroup>
                        ))}
                      </select>
                      <input
                        type="number"
                        min={40}
                        max={1000}
                        value={ov.width ?? ''}
                        onChange={(e) => setOverride(f.name, { width: e.target.value ? parseInt(e.target.value, 10) : undefined })}
                        placeholder="auto"
                        className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                      />
                      <select
                        value={(isLookupOverride || isMultiSelectOverride) ? '' : (ov.linked_form_id ?? '')}
                        disabled={isLookupOverride || isMultiSelectOverride}
                        title={(isLookupOverride || isMultiSelectOverride) ? 'A lookup / multi-select column can’t also open a linked form — they’re mutually exclusive.' : undefined}
                        onChange={(e) => setOverride(f.name, { linked_form_id: e.target.value || undefined })}
                        className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground disabled:opacity-40 disabled:cursor-not-allowed"
                      >
                        <option value="">— none —</option>
                        {appForms.map((form) => (
                          <option key={form.id} value={form.id}>{form.name}</option>
                        ))}
                      </select>
                      <div className="flex items-center gap-0.5">
                        <button
                          onClick={() => setOverride(f.name, { read_only: !readOnly })}
                          className={`p-1 rounded transition-colors ${
                            readOnly
                              ? 'text-warning bg-warning/10'
                              : 'text-muted-foreground hover:text-foreground hover:bg-white/5'
                          }`}
                          title={readOnly ? 'Read-only — click to allow editing' : 'Make column read-only'}
                        >
                          {readOnly ? <PencilOff className="h-3.5 w-3.5" /> : <Pencil className="h-3.5 w-3.5" />}
                        </button>
                        <button
                          onClick={() => setOverride(f.name, { hidden: !hidden })}
                          className="p-1 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors"
                          title={hidden ? 'Show column' : 'Hide column'}
                        >
                          {hidden ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                        </button>
                      </div>
                    </div>

                    {/* Secondary row — when the override is "Lookup" or
                        "Multi Select". Picks which Lookup definition drives the
                        cell dropdown. Collapsed behind the per-column expand chevron. */}
                    {(isLookupOverride || isMultiSelectOverride) && expanded && (
                      <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                        <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                          {isMultiSelectOverride ? 'Options source (lookup)' : 'Lookup source'}
                        </label>
                        {appLookups.length === 0 ? (
                          <p className="text-[11px] text-warning italic">
                            No lookups defined in this app yet — create one under Lookups first.
                          </p>
                        ) : (
                          <select
                            value={ov.lookup_id ?? ''}
                            onChange={(e) => setOverride(f.name, { lookup_id: e.target.value || undefined })}
                            className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                          >
                            <option value="">— select a lookup —</option>
                            {appLookups.map((l) => (
                              <option key={l.id} value={l.id}>
                                {l.name} ({l.lookup_type})
                              </option>
                            ))}
                          </select>
                        )}
                        {lookupMissing && appLookups.length > 0 && (
                          <span className="text-[11px] text-warning italic">
                            Pick a lookup, otherwise the cell falls back to the column's native rendering.
                          </span>
                        )}
                      </div>
                    )}

                    {/* What the field fills on pick (set on the field, applies
                        everywhere). Per-grid maps are legacy: only shown — and
                        editable — when this grid still carries one. */}
                    {expanded && (isLookupOverride || isRelationCol || isRelationOverride || !!linkOf(f)) && (
                      <FieldFillsNote field={f} />
                    )}
                    {isLookupOverride && ov.lookup_id && expanded && (ov.lookup_field_map ?? []).length > 0 && <LegacyMapLabel />}
                    {isLookupOverride && ov.lookup_id && expanded && (ov.lookup_field_map ?? []).length > 0 && (
                      <LookupColumnMap
                        orgId={orgId!}
                        lookupId={ov.lookup_id}
                        targetOptions={gridColumnOptions}
                        value={ov.lookup_field_map ?? []}
                        onChange={(next) => setOverride(f.name, { lookup_field_map: next })}
                        defaultTarget={f.name}
                      />
                    )}

                    {/* Linked form → grid column mapping (PITAI-306). Hidden for
                        lookup columns — lookup and linked form are exclusive. */}
                    {ov.linked_form_id && !isLookupOverride && expanded && (
                      <FormColumnMap
                        orgId={orgId!}
                        appId={appId!}
                        formId={ov.linked_form_id}
                        targetOptions={gridColumnOptions}
                        value={ov.form_field_map ?? []}
                        onChange={(next) => setOverride(f.name, { form_field_map: next })}
                      />
                    )}

                    {/* Related table. Auto-resolved from the column's relation
                        (the field's FK or a table_relationships entry) and shown
                        READ-ONLY — the link is defined by the schema, not picked
                        here. A picker is offered only when the column has no
                        established relation, so a plain column can still be
                        pointed at a table. */}
                    {(isRelationCol || isRelationOverride) && expanded && (
                      autoRelatedTableId ? (
                        <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                          <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                            Related table
                          </label>
                          <span className="text-foreground/80 font-medium">
                            {tableNameById[autoRelatedTableId] ?? 'linked table'}
                          </span>
                          <span className="text-[10px] text-muted-foreground/60">from the column's relationship</span>
                        </div>
                      ) : (
                        <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                          <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                            Related table
                          </label>
                          <select
                            value={ov.relation_table_id ?? ''}
                            onChange={(e) => setOverride(f.name, { relation_table_id: e.target.value || undefined })}
                            className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                          >
                            <option value="">— select a table —</option>
                            {appTables.filter((t) => t.id !== grid?.table_id).map((t) => (
                              <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                            ))}
                          </select>
                          {!ov.relation_table_id && (
                            <span className="text-[11px] text-warning italic">Pick a table to link to.</span>
                          )}
                        </div>
                      )
                    )}

                    {/* Relation → grid column mapping: related-table columns →
                        this grid's columns. */}
                    {(isRelationCol || isRelationOverride) && effectiveRelatedTableId && expanded && (ov.relation_field_map ?? []).length > 0 && <LegacyMapLabel />}
                    {(isRelationCol || isRelationOverride) && effectiveRelatedTableId && expanded && (ov.relation_field_map ?? []).length > 0 && (
                      <RelationColumnMap
                        orgId={orgId!}
                        relatedTableId={effectiveRelatedTableId}
                        targetOptions={gridColumnOptions}
                        value={ov.relation_field_map ?? []}
                        onChange={(next) => setOverride(f.name, { relation_field_map: next })}
                        defaultTarget={f.name}
                      />
                    )}

                    {/* Per-column rules — the formula-rule override + the
                        general column rules (validation/default/etc.). Formula
                        tab is only shown for formula-type columns. */}
                    {/* How the cell is DRAWN — never what it stores. Left on
                        "Automatic", the grid adds mail/dial/open affordances to
                        values that look like addresses and chips a column whose
                        values are a short repeating set. Set it explicitly to
                        force one on, or "Plain text" to opt the column out. */}
                    {expanded && (
                      <div className="mt-1.5 ml-7 flex items-center gap-2 text-xs">
                        <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                          Display
                        </label>
                        <select
                          value={ov.display_style ?? 'auto'}
                          onChange={(e) => setOverride(f.name, {
                            display_style: e.target.value as ColumnOverride['display_style'],
                          })}
                          className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                        >
                          <option value="auto">Automatic</option>
                          <option value="plain">Plain text</option>
                          <option value="chip">Colored chip</option>
                          <option value="avatar">Initials avatar + name</option>
                          <option value="link">Link / mail / dial</option>
                        </select>
                      </div>
                    )}

                    {expanded && (
                      <ColumnRulesTabs
                        appId={appId!}
                        scopeId={f.name}
                        filterTableId={grid?.table_id ?? null}
                        showFormulaTab={isFormulaOverride}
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

          {/* Row-level rules — bound at scope='table', fire on every row
              save in this grid (and anywhere else the table is written).
              Author cross-field validations here (e.g. end_date > start_date)
              that need the full row, not just a single column. */}
          {grid?.table_id && (
            <div className="mt-4 rounded-md border border-border bg-card/50 px-3 py-2.5 space-y-2">
              <RulesPicker
                appId={appId!}
                scope="table"
                scopeId={grid.table_id}
                filterTableId={grid.table_id}
                title="Row-level rules"
              />
              <p className="text-[10px] text-muted-foreground/70">
                Rules attached here fire on every row save with the full row
                context — ideal for cross-field validations
                (<code className="font-mono">end_date {'>'} start_date</code>) that
                need access to every column, not just the one being edited.
                Applies to all writes to this table — forms, grids, API,
                workflows.
              </p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
