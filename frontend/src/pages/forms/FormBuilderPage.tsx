import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import {
  ArrowLeft, Plus, Trash2, GripVertical, Layers,
  Play, Settings2, CheckCircle2, Globe, Table2, Search, X, Check, Pencil, Download, Eye, EyeOff, PanelLeft,
} from 'lucide-react'
import { useState, useCallback, useEffect, useMemo } from 'react'
import {
  DndContext, closestCenter, pointerWithin, PointerSensor, useSensor, useSensors,
  useDroppable, useDraggable,
  type CollisionDetection, type DragEndEvent,
} from '@dnd-kit/core'
import {
  SortableContext, sortableKeyboardCoordinates, verticalListSortingStrategy,
  useSortable, arrayMove,
} from '@dnd-kit/sortable'
import { KeyboardSensor } from '@dnd-kit/core'
import { CSS } from '@dnd-kit/utilities'
import { FieldFillsNote } from '@/components/columns/FieldFillsNote'
import { linkOf } from '@/utils/links'
import { formsApi } from '@/api/forms'
import { tablesApi } from '@/api/tables'
import { fieldsApi } from '@/api/fields'
import { designerApi } from '@/api/designer'
import { lookupsApi } from '@/api/lookups'
import { Input, Textarea } from '@/components/ui/input'
import { Select } from '@/components/ui/select'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { RulesPicker } from '@/components/rules/RulesPicker'
import { FormulaRulePicker } from '@/components/rules/FormulaRulePicker'
import { RelationDisplayFieldSelect } from '@/components/ui/RelationPickerCell'
import { FIELD_TYPE_GROUPS } from '@/utils/constants'
import { cn } from '@/utils/cn'
import { dashboardsApi } from '@/api/reports'
import type { RecordPickerConfig } from '@/types/form'
import type { Table } from '@/types/table'
import { humanizeColumnName } from '@/utils/cellDisplay'
import { isIdColumn, titleColumn } from '@/utils/recordLabels'
import { recordPageFormId } from '@/components/dashboards/recordTarget'
import { useMediaQuery } from '@/hooks/useMediaQuery'
import type { FormField, Field, FormTab, TableRelationship } from '@/types'

// One row of a form column-mapping (lookup or relation). `hidden` rows are
// treated as unmapped — skipped at runtime (no auto-fill).
type FormMapRow = { source: string; target: string; hidden?: boolean }
import type { DataGridAttachment } from '@/types/form'
import { dataGridsApi } from '@/api/dataGrids'

// All-fields pseudo-tab key (no filtering). Real tab droppables use `tab-<index>`.
const ALL_TAB_KEY = 'all'

export interface ChildSection {
  id: string
  relationship_id: string
  child_table_id: string
  child_table_name: string
  fk_column: string
  label: string
  columns: string[]
  column_labels: Record<string, string>
  /** Tab index this child section is shown in. `null`/undefined = no tab (legacy / unassigned). */
  tab_index?: number | null
}

// ── Debounced label input for child section ────────────────────────────────

/** Text input that mirrors a parent-controlled value locally so onChange
 *  doesn't fire a save mutation on every keystroke. Commits on blur or
 *  Enter, and resyncs from parent if the parent value changes externally
 *  (e.g. after a successful save round-trip or a different field's save
 *  refetches the form). */
function ChildSectionLabelInput({
  value,
  onCommit,
  placeholder,
}: {
  value: string
  onCommit: (v: string) => void
  placeholder?: string
}) {
  const [local, setLocal] = useState(value)
  useEffect(() => { setLocal(value) }, [value])

  const commit = () => {
    if (local !== value) onCommit(local)
  }

  return (
    <input
      value={local}
      onChange={(e) => setLocal(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur() }}
      placeholder={placeholder}
      className="h-7 w-full text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
    />
  )
}


// ── Lookup preview ──────────────────────────────────────────────────────────

function LookupFieldPreview({ lookupId }: { lookupId: string }) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 30_000,
  })
  return (
    <select
      disabled
      className="w-full h-7 px-2 text-xs bg-surface border border-border rounded text-muted-foreground"
    >
      <option value="">Dropdown — {options.length} option(s)</option>
      {options.slice(0, 5).map((o) => (
        <option key={o.value} value={o.value}>{o.label}</option>
      ))}
    </select>
  )
}

// ── Lookup → form-field column mapping ───────────────────────────────────────
// When a lookup field is picked in the rendered form, each source lookup column
// is copied into the chosen target form field. Mirrors the DataGrid
// column-override LookupColumnMap. `target` is the destination field's
// table field_id (form values are keyed by field_id at runtime).
function FormLookupColumnMap({
  lookupId, targetOptions, value, onChange,
}: {
  lookupId: string
  targetOptions: Array<{ id: string; name: string }>
  value: FormMapRow[]
  onChange: (next: FormMapRow[]) => void
}) {
  const { data: options = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId),
    enabled: !!lookupId,
    staleTime: 60_000,
  })
  // Source columns = value/label + every extra column seen on the resolved rows.
  const sourceCols = useMemo(() => {
    const set = new Set<string>(['value', 'label'])
    for (const o of options.slice(0, 50)) for (const k of Object.keys(o.extras ?? {})) set.add(k)
    return [...set]
  }, [options])

  const rows = value.length > 0 ? value : []
  const setRow = (i: number, patch: Partial<FormMapRow>) =>
    onChange(rows.map((r, idx) => (idx === i ? { ...r, ...patch } : r)))
  const addRow = () => onChange([...rows, { source: '', target: '' }])
  const removeRow = (i: number) => onChange(rows.filter((_, idx) => idx !== i))

  return (
    <div className="ml-1 space-y-1.5">
      <label className="text-[10px] uppercase tracking-widest text-muted-foreground">
        Auto-fill on pick
      </label>
      {rows.map((r, i) => (
        <div key={i} className={cn('flex items-center gap-1.5 text-xs', r.hidden && 'opacity-50')}>
          <select
            value={r.source}
            onChange={(e) => setRow(i, { source: e.target.value })}
            className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          >
            <option value="">— lookup column —</option>
            {sourceCols.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
          <span className="text-muted-foreground">→</span>
          <select
            value={r.target}
            onChange={(e) => setRow(i, { target: e.target.value })}
            className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          >
            <option value="">— form field —</option>
            {targetOptions.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          <button
            onClick={() => setRow(i, { hidden: !r.hidden })}
            className={cn('p-1 rounded', r.hidden ? 'text-warning' : 'text-muted-foreground/50 hover:text-foreground')}
            title={r.hidden ? 'Hidden — treated as unmapped (not filled). Click to enable.' : 'Hide this mapping (treat as unmapped)'}
          >
            {r.hidden ? <EyeOff className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
          </button>
          <button onClick={() => removeRow(i)} className="p-1 rounded text-muted-foreground/50 hover:text-destructive" title="Remove mapping">
            <X className="h-3 w-3" />
          </button>
        </div>
      ))}
      <button onClick={addRow} className="flex items-center gap-1 text-[11px] text-primary hover:underline">
        <Plus className="h-3 w-3" /> Add mapping
      </button>
    </div>
  )
}

// ── Relation → form-field column mapping ("join" pull-through) ───────────────
// Source columns are the LINKED table's columns. On picking a related record in
// the rendered form, each source column of that record is copied into the
// chosen target form field. `target` is the destination field's table field_id.
function FormRelationColumnMap({
  orgId, relatedTableId, targetOptions, value, onChange,
}: {
  orgId: string
  relatedTableId: string
  targetOptions: Array<{ id: string; name: string }>
  value: FormMapRow[]
  onChange: (next: FormMapRow[]) => void
}) {
  const { data: tableInfo } = useQuery({
    queryKey: ['table', relatedTableId],
    queryFn: () => tablesApi.get(orgId, relatedTableId),
    enabled: !!relatedTableId,
    staleTime: 300_000,
  })
  const tableName = tableInfo?.display_name || tableInfo?.name || 'linked table'
  // Qualify each source column with the linked table name (e.g. "emp.salary").
  const sourceCols = useMemo(
    () => (tableInfo?.fields ?? []).filter((f) => !f.is_system).map((f) => ({ name: f.name, label: `${tableName}.${f.name}` })),
    [tableInfo, tableName],
  )
  const rows = value.length > 0 ? value : []
  const setRow = (i: number, patch: Partial<FormMapRow>) =>
    onChange(rows.map((r, idx) => (idx === i ? { ...r, ...patch } : r)))

  return (
    <div className="ml-1 space-y-1.5">
      <label className="text-[10px] uppercase tracking-widest text-muted-foreground">
        Pull columns from {tableName}
      </label>
      {rows.map((r, i) => (
        <div key={i} className={cn('flex items-center gap-1.5 text-xs', r.hidden && 'opacity-50')}>
          <select
            value={r.source}
            onChange={(e) => setRow(i, { source: e.target.value })}
            className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          >
            <option value="">— linked column —</option>
            {sourceCols.map((c) => <option key={c.name} value={c.name}>{c.label}</option>)}
          </select>
          <span className="text-muted-foreground">→</span>
          <select
            value={r.target}
            onChange={(e) => setRow(i, { target: e.target.value })}
            className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          >
            <option value="">— form field —</option>
            {targetOptions.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
          </select>
          <button
            onClick={() => setRow(i, { hidden: !r.hidden })}
            className={cn('p-1 rounded', r.hidden ? 'text-warning' : 'text-muted-foreground/50 hover:text-foreground')}
            title={r.hidden ? 'Hidden — treated as unmapped (not filled). Click to enable.' : 'Hide this mapping (treat as unmapped)'}
          >
            {r.hidden ? <EyeOff className="h-3 w-3" /> : <Eye className="h-3 w-3" />}
          </button>
          <button onClick={() => onChange(rows.filter((_, idx) => idx !== i))} className="p-1 rounded text-muted-foreground/50 hover:text-destructive" title="Remove mapping">
            <X className="h-3 w-3" />
          </button>
        </div>
      ))}
      <button onClick={() => onChange([...rows, { source: '', target: '' }])} className="flex items-center gap-1 text-[11px] text-primary hover:underline">
        <Plus className="h-3 w-3" /> Add mapping
      </button>
    </div>
  )
}

// ── Sortable field row ──────────────────────────────────────────────────────

interface SortableFieldRowProps {
  ff: FormField
  tableField: Field | undefined
  allFormFields: FormField[]
  allTableFields: Field[]
  orgId: string
  appId: string
  appLookups: Array<{ id: string; name: string; lookup_type: string }>
  appTables: Array<{ id: string; name: string; display_name?: string | null }>
  onRemove: () => void
}

function SortableFieldRow({ ff, tableField, allFormFields, allTableFields, orgId, appId, appLookups, appTables, onRemove }: SortableFieldRowProps) {
  const qc = useQueryClient()
  const [label, setLabel] = useState(ff.label ?? '')

  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: ff.id })
  // zIndex 50 (not 10) so a card dragged out of the open drawer floats above
  // the z-40 drawer/aside instead of disappearing behind it.
  const style = { transform: CSS.Transform.toString(transform), transition, opacity: isDragging ? 0.4 : 1, zIndex: isDragging ? 50 : undefined }

  const updateMutation = useMutation({
    mutationFn: (data: Parameters<typeof formsApi.updateField>[3]) =>
      formsApi.updateField(orgId, appId, ff.id, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['form-fields', ff.form_id] }),
  })

  const effectiveType = ff.field_type_override ?? tableField?.field_type ?? 'text'
  const currentColSpan = ff.col_span ?? 4
  const colSpanClass = ({ 1: 'col-span-1', 2: 'col-span-2', 3: 'col-span-3', 4: 'col-span-4' } as Record<number, string>)[currentColSpan] ?? 'col-span-4'
  const hasCondition = !!ff.visibility_condition

  // Per-field "render as" buckets that warrant extra configuration. All of it
  // is shown INLINE (no expand/collapse) — the lookup select + its auto-fill
  // map, the formula picker + field rules, and the relation display column all
  // appear automatically as soon as that field type is chosen.
  const isLookup = effectiveType === 'lookup'
  const isFormula = effectiveType === 'formula'
  // "render as Relation" — either a real FK column, or a column explicitly
  // overridden to Table-Link (which then needs a target table picked here).
  const isRelationOverride = effectiveType === 'relation'
  // The table this relation links to: a real FK's related_table_id, else the
  // table the user picked for the override.
  const effectiveRelatedTableId = tableField?.related_table_id ?? ff.relation_table_id ?? null
  const isRelation = !!effectiveRelatedTableId && (effectiveType === 'relation' || !ff.field_type_override)

  // Target options for the lookup→field auto-fill mapping: every OTHER form
  // field, keyed by its table field_id (form values are keyed by field_id).
  const mapTargetOptions = useMemo(
    () =>
      allFormFields
        .filter((x) => x.id !== ff.id)
        .map((x) => {
          const tf = allTableFields.find((t) => t.id === x.field_id)
          return { id: x.field_id, name: x.label || tf?.name || x.field_id }
        }),
    [allFormFields, allTableFields, ff.id],
  )

  return (
    <div
      ref={setNodeRef}
      style={style}
      className={`rounded-lg border bg-surface min-w-0 ${colSpanClass} ${isDragging ? 'shadow-lg border-primary/30' : 'border-border'}`}
    >
      <div className="flex items-start gap-3 p-3">
        <button className="mt-0.5 cursor-grab active:cursor-grabbing text-muted-foreground/30 hover:text-muted-foreground shrink-0 touch-none" {...attributes} {...listeners}>
          <GripVertical className="h-4 w-4" />
        </button>

        <div className="flex-1 min-w-0 space-y-2">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-sm font-medium text-foreground truncate min-w-0">{tableField?.name ?? ff.field_id}</span>
            <div className="flex items-center gap-1.5 ml-auto shrink-0 flex-wrap justify-end">
              <label className="flex items-center gap-1 text-xs text-muted-foreground cursor-pointer select-none px-1">
                <input type="checkbox" checked={ff.is_required} onChange={(e) => updateMutation.mutate({ is_required: e.target.checked })} className="h-3.5 w-3.5 rounded" />
                Req
              </label>
              <label className="flex items-center gap-1 text-xs text-muted-foreground cursor-pointer select-none px-1" title="Read-only — shown but not editable in the form">
                <input type="checkbox" checked={ff.is_readonly} onChange={(e) => updateMutation.mutate({ is_readonly: e.target.checked })} className="h-3.5 w-3.5 rounded" />
                Read-only
              </label>
              <button onClick={onRemove} className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <div className="flex items-center gap-1">
              <div className="w-36 min-w-0 max-w-full">
                <Select
                  value={effectiveType}
                  onValueChange={(v) => {
                    // Drop the stale lookup_id when switching away from
                    // "lookup" so it doesn't linger in the DB.
                    const patch: Parameters<typeof updateMutation.mutate>[0] = { field_type_override: v }
                    if (v !== 'lookup' && ff.lookup_id) patch.lookup_id = null
                    updateMutation.mutate(patch)
                  }}
                  groups={FIELD_TYPE_GROUPS}
                  className="h-7 text-xs py-0 w-full"
                />
              </div>
              {ff.field_type_override && (
                <button
                  onClick={() => {
                    const patch: Parameters<typeof updateMutation.mutate>[0] = { field_type_override: null }
                    if (ff.lookup_id) patch.lookup_id = null
                    updateMutation.mutate(patch)
                  }}
                  className="text-[10px] text-muted-foreground hover:text-foreground underline"
                >
                  reset
                </button>
              )}
            </div>
            <div className="flex items-stretch h-7 rounded border border-border overflow-hidden shrink-0 ml-auto" title="Column width">
              {([
                { v: 1, label: '1/4' },
                { v: 2, label: '1/2' },
                { v: 3, label: '3/4' },
                { v: 4, label: 'Full' },
              ] as const).map(({ v, label }) => (
                <button
                  key={v}
                  onClick={() => updateMutation.mutate({ col_span: v })}
                  className={`px-2.5 text-xs font-mono border-r border-border last:border-r-0 transition-colors ${
                    currentColSpan === v
                      ? 'bg-primary text-primary-foreground'
                      : 'text-muted-foreground hover:bg-muted/50'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <Input
            placeholder={`Label (default: ${tableField?.name ?? ''})`}
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            onBlur={() => { if (label !== (ff.label ?? '')) updateMutation.mutate({ label: label || undefined }) }}
            className="h-7 text-xs"
          />
          {/* Type-specific config is shown INLINE (always visible for that
              field type) so users don't have to expand to pick a lookup /
              formula / relation. The per-field chevron expands only to reveal
              advanced extras: the lookup→field auto-fill map (lookup) and the
              field rules (formula). */}
          {isFormula && (
            <div className="flex items-center gap-2 text-xs">
              <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                Formula
              </label>
              <FormulaRulePicker appId={appId} scope="form_field" scopeId={ff.id} />
            </div>
          )}
          {isLookup && (
            <div className="flex flex-col gap-1 text-xs">
              <div className="flex items-center gap-2">
                <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                  Lookup
                </label>
                {ff.field_type_override === 'lookup' ? (
                  appLookups.length === 0 ? (
                    <p className="text-[11px] text-warning italic">
                      No lookups in this app yet — create one under Lookups first.
                    </p>
                  ) : (
                    <select
                      value={ff.lookup_id ?? ''}
                      onChange={(e) => updateMutation.mutate({ lookup_id: e.target.value || null })}
                      className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary flex-1 w-full min-w-0"
                    >
                      <option value="">— select a lookup —</option>
                      {appLookups.map((l) => (
                        <option key={l.id} value={l.id}>
                          {l.name} ({l.lookup_type})
                        </option>
                      ))}
                    </select>
                  )
                ) : tableField?.formula ? (
                  <LookupFieldPreview lookupId={tableField.formula} />
                ) : null}
              </div>
              {ff.field_type_override === 'lookup' && !ff.lookup_id && appLookups.length > 0 && (
                <span className="text-[11px] text-warning italic">
                  Pick a lookup, otherwise the field falls back to plain text.
                </span>
              )}
            </div>
          )}
          {/* Related table picker — only when the column ISN'T already a real
              FK. Lets the user point this Table-Link at any app table; the
              runtime record-picker resolves the target from relation_table_id. */}
          {isRelationOverride && !tableField?.related_table_id && (
            <div className="flex items-center gap-2 text-xs">
              <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                Related table
              </label>
              <select
                value={ff.relation_table_id ?? ''}
                onChange={(e) => updateMutation.mutate({ relation_table_id: e.target.value || null })}
                className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              >
                <option value="">— select a table —</option>
                {appTables.filter((t) => t.id !== tableField?.table_id).map((t) => (
                  <option key={t.id} value={t.id}>{t.display_name || t.name}</option>
                ))}
              </select>
              {!ff.relation_table_id && (
                <span className="text-[11px] text-warning italic">Pick a table to link to.</span>
              )}
            </div>
          )}

          {isRelation && effectiveRelatedTableId && (
            <div className="flex items-center gap-2 text-xs">
              <label className="text-[10px] uppercase tracking-widest text-muted-foreground shrink-0">
                Display column
              </label>
              <RelationDisplayFieldSelect
                orgId={orgId}
                relatedTableId={effectiveRelatedTableId}
                value={ff.relation_display_field}
                onChange={(v) => updateMutation.mutate({ relation_display_field: v ?? null })}
                className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
              />
            </div>
          )}

          {/* Relation → form-field "join" mapping. On picking a related record,
              each chosen linked-table column is copied into the target field. */}
          {/* What the field fills on pick — set on the field, applies in every
              form, grid and app. Per-form maps are legacy and only shown while
              this form still carries one. */}
          {(isRelation || isLookup || !!linkOf(tableField)) && (
            <FieldFillsNote field={tableField} className="flex items-start gap-2 text-[11px] text-muted-foreground" />
          )}
          {isRelation && effectiveRelatedTableId && (ff.relation_field_map ?? []).length > 0 && (
            <p className="text-[10px] uppercase tracking-widest text-warning">Legacy fill map — this form only. Move it to the field's Link settings.</p>
          )}
          {isRelation && effectiveRelatedTableId && (ff.relation_field_map ?? []).length > 0 && (
            <FormRelationColumnMap
              orgId={orgId}
              relatedTableId={effectiveRelatedTableId}
              targetOptions={mapTargetOptions}
              value={ff.relation_field_map ?? []}
              onChange={(next) => updateMutation.mutate({ relation_field_map: next })}
            />
          )}

          {/* Lookup → form-field auto-fill mapping, shown inline as soon as a
              lookup is chosen. On pick, each source lookup column is copied
              into the chosen target form field. */}
          {isLookup && ff.lookup_id && (ff.lookup_field_map ?? []).length > 0 && (
            <p className="text-[10px] uppercase tracking-widest text-warning">Legacy fill map — this form only. Move it to the field's Link settings.</p>
          )}
          {isLookup && ff.lookup_id && (ff.lookup_field_map ?? []).length > 0 && (
            <FormLookupColumnMap
              lookupId={ff.lookup_id}
              targetOptions={mapTargetOptions}
              value={ff.lookup_field_map ?? []}
              onChange={(next) => updateMutation.mutate({ lookup_field_map: next })}
            />
          )}

          {/* Legacy inline visibility condition — kept editable so it can be
              cleared and re-created as a Visibility rule. */}
          {hasCondition && (
            <div className="rounded-md border border-warning/40 bg-warning/5 px-3 py-2 flex items-start gap-2">
              <p className="text-[11px] text-foreground/80 flex-1">
                This field has a legacy inline visibility condition. Re-create it as a Visibility rule in the Rules library, then clear the inline condition.
              </p>
              <button
                onClick={() => updateMutation.mutate({ visibility_condition: null })}
                className="text-[10px] text-destructive hover:underline shrink-0"
              >
                Clear inline
              </button>
            </div>
          )}

          {/* Visibility rules — available on every form field. */}
          <div className="rounded-md border border-border bg-card/50 px-3 py-2.5 space-y-2">
            <RulesPicker
              appId={appId}
              scope="form_field"
              scopeId={ff.id}
              filterTableId={tableField?.table_id ?? null}
              filterKind="visibility"
              title="Visibility rules"
            />
            <p className="text-[10px] text-muted-foreground/70">
              Attach a visibility rule to hide or show this field based on a condition. Define rules in the Rules library.
            </p>
          </div>

          {/* Field rules (validation / default / formula) — shown inline for
              formula fields, mirroring the DataGrid where Column Rules appear
              only on formula columns. */}
          {isFormula && (
            <div className="rounded-md border border-border bg-card/50 px-3 py-2.5 space-y-2">
              <RulesPicker
                appId={appId}
                scope="form_field"
                scopeId={ff.id}
                filterTableId={tableField?.table_id ?? null}
                title="Field rules"
              />
              <p className="text-[10px] text-muted-foreground/70">
                Rules attached here run on form submission (validation, default value) and live as the user types (visibility). Define them once in the Rules library; the same predicate can also bind to grid columns and workflow branches.
              </p>
            </div>
          )}
        </div>
      </div>

    </div>
  )
}

// ── Main page ───────────────────────────────────────────────────────────────

export function FormBuilderPage() {
  const { orgId, appId, formId } = useParams<{ orgId: string; appId: string; formId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showSettings, setShowSettings] = useState(false)
  const [settingsTab, setSettingsTab] = useState<'success' | 'children' | 'picker'>('success')
  const [fieldSearch, setFieldSearch] = useState('')
  // Responsive panel placement. Available Fields lives inline at lg+ (iPad
  // landscape and up); Tabs inline only at xl+ (desktop). Below those widths
  // the collapsed pane(s) move into a left drawer toggled from the header.
  const isLgUp = useMediaQuery('(min-width: 1024px)') // Available Fields inline
  const isXlUp = useMediaQuery('(min-width: 1280px)') // Tabs inline
  const [drawerOpen, setDrawerOpen] = useState(false) // closed by default → panels hidden on small screens
  const [isDragging, setIsDragging] = useState(false) // hide backdrop mid-drag so drag-to-tab works
  // Which tab is currently being viewed/edited. `ALL_TAB_KEY` shows everything
  // (and is the only option when no tabs are configured). Otherwise it's the
  // string form of a tab index (e.g. "0", "1") or "unassigned" for items with
  // no tab_index yet.
  const [selectedTabKey, setSelectedTabKey] = useState<string>(ALL_TAB_KEY)

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )

  // Prefer a tab droppable when the pointer is over one — otherwise the
  // SortableContext's neighbouring fields can win the closest-center race and
  // drag-to-tab silently turns into a no-op sort.
  const collisionDetection: CollisionDetection = useCallback((args) => {
    const pointerHits = pointerWithin(args)
    const tabHit = pointerHits.find((c) => String(c.id).startsWith('tab-'))
    if (tabHit) return [tabHit]
    if (pointerHits.length > 0) return pointerHits
    return closestCenter(args)
  }, [])

  const { data: form } = useQuery({
    queryKey: ['form', formId],
    queryFn: () => formsApi.get(orgId!, appId!, formId!),
    enabled: !!formId,
  })

  const { data: formFields = [] } = useQuery({
    queryKey: ['form-fields', formId],
    queryFn: () => formsApi.listFields(orgId!, appId!, formId!),
    enabled: !!formId,
  })

  const { data: table } = useQuery({
    queryKey: ['table', form?.table_id],
    queryFn: () => tablesApi.get(orgId!, form!.table_id),
    enabled: !!form?.table_id,
    staleTime: 0,
  })

  // Load all app tables and relationships for child sections
  const { data: allTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  const { data: designerLayout } = useQuery({
    queryKey: ['designer-layout', orgId, appId],
    queryFn: () => designerApi.getLayout(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  // App lookups — fetched once and threaded into each field row so the
  // "field type override = lookup" picker has a list of choices.
  const { data: appLookups = [] } = useQuery({
    queryKey: ['lookups', orgId, appId],
    queryFn: () => lookupsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  const updateFormMutation = useMutation({
    mutationFn: (data: Parameters<typeof formsApi.update>[3]) => formsApi.update(orgId!, appId!, formId!, data),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['form', formId] }),
  })

  const addFieldMutation = useMutation({
    mutationFn: (fieldId: string) => {
      // Drop the field onto whichever tab the user is currently viewing so it
      // doesn't silently land in tab 0 when they're working further down.
      const targetTabIdx = selectedTabKey !== ALL_TAB_KEY ? Number(selectedTabKey) : undefined
      return formsApi.addField(orgId!, appId!, formId!, {
        field_id: fieldId,
        display_order: formFields.length,
        is_required: false,
        ...(Number.isFinite(targetTabIdx) ? { step_number: targetTabIdx } : {}),
      })
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['form-fields', formId] }),
  })

  const removeFieldMutation = useMutation({
    mutationFn: (formFieldId: string) => formsApi.removeField(orgId!, appId!, formFieldId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['form-fields', formId] }),
  })

  const reorderMutation = useMutation({
    mutationFn: (updates: { id: string; display_order: number }[]) =>
      Promise.all(updates.map(({ id, display_order }) => formsApi.updateField(orgId!, appId!, id, { display_order }))),
  })

  // Create a brand-new field on the parent table and immediately add it to this form.
  const createFieldMutation = useMutation({
    mutationFn: async (rawName: string) => {
      const name = rawName.trim().toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '')
      if (!name || !form?.table_id) throw new Error('Invalid field name')
      const created = await fieldsApi.create(orgId!, form.table_id, {
        name,
        field_type: 'text',
        is_required: false,
      })
      const targetTabIdx = selectedTabKey !== ALL_TAB_KEY ? Number(selectedTabKey) : undefined
      await formsApi.addField(orgId!, appId!, formId!, {
        field_id: created.id,
        display_order: formFields.length,
        is_required: false,
        ...(Number.isFinite(targetTabIdx) ? { step_number: targetTabIdx } : {}),
      })
      return created
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['table', form?.table_id] })
      qc.invalidateQueries({ queryKey: ['form-fields', formId] })
      qc.invalidateQueries({ queryKey: ['tables', orgId, appId] })
      setFieldSearch('')
    },
  })

  const sortedFormFields = [...formFields].sort((a, b) => a.display_order - b.display_order)
  const addedFieldIds = new Set(formFields.map((ff) => ff.field_id))
  const availableFields = (table?.fields ?? []).filter((f) => !f.is_primary_key && !addedFieldIds.has(f.id))
  const trimmedSearch = fieldSearch.trim().toLowerCase()
  const filteredAvailableFields = trimmedSearch
    ? availableFields.filter((f) =>
        f.name.toLowerCase().includes(trimmedSearch) ||
        (f.label ?? '').toLowerCase().includes(trimmedSearch),
      )
    : availableFields
  // Suggest "Create field" when the search has text and no field on the table
  // (added or available) matches by name. Only allow if the table is editable
  // (not a system / not a primary-key-only table).
  const allTableFieldNames = new Set((table?.fields ?? []).map((f) => f.name.toLowerCase()))
  const canSuggestCreate = trimmedSearch.length > 0
    && filteredAvailableFields.length === 0
    && !allTableFieldNames.has(trimmedSearch)
    && !!form?.table_id
  // Tabs are persisted in the legacy `steps_config` column (renamed in UI only).
  const tabs: FormTab[] = (form?.steps_config as FormTab[] | null | undefined) ?? []
  const hasTabs = tabs.length > 0
  const successConfig = form?.success_config ?? { type: 'message', message: 'Thank you! Your response has been recorded.', redirect_url: '' }
  // Draft state for the success-page text inputs so typing is local — we
  // commit to the backend on blur instead of per-keystroke, which would
  // fire a PATCH for every character.
  const [successDraft, setSuccessDraft] = useState({
    message: successConfig.message ?? '',
    redirect_url: successConfig.redirect_url ?? '',
    submit_label: successConfig.submit_label ?? '',
  })
  useEffect(() => {
    setSuccessDraft({
      message: successConfig.message ?? '',
      redirect_url: successConfig.redirect_url ?? '',
      submit_label: successConfig.submit_label ?? '',
    })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [successConfig.message, successConfig.redirect_url, successConfig.submit_label])
  const commitSuccessField = (field: 'message' | 'redirect_url' | 'submit_label') => {
    const next = successDraft[field]
    if (next === (successConfig[field] ?? '')) return
    updateFormMutation.mutate({ success_config: { ...successConfig, [field]: next } })
  }
  // One-to-many / many-to-one relationships where this form's table is the
  // parent (i.e. the FK column lives on the OTHER side, not this table).
  // The DB Designer and backend service have inconsistent conventions about
  // which side (from_table_id vs to_table_id) holds the FK for one_to_many,
  // so we identify the "child" side empirically: it's the side whose table
  // has a column matching `fk_column_name`.
  const allRelationships: TableRelationship[] = (designerLayout as { relationships?: TableRelationship[] } | undefined)?.relationships ?? []
  const childRelationships = allRelationships.filter((r) => {
    if (!r.fk_column_name) return false
    if (r.relationship_type !== 'one_to_many' && r.relationship_type !== 'many_to_one') return false
    // Skip self-references (table related to itself).
    if (r.from_table_id === r.to_table_id) return false
    // The form's table is the PARENT (so the other side is an embeddable child
    // grid) based on the relationship's DIRECTION — not on whether a column
    // name happens to match. A shared join key (e.g. `pa_number` present on
    // both the parent and its children) previously made the name-based check
    // wrongly exclude valid children, so only one related grid showed.
    //   many_to_one: child -> parent  ⇒ parent is to_table
    //   one_to_many: parent -> child  ⇒ parent is from_table
    const formIsParent =
      (r.relationship_type === 'many_to_one' && r.to_table_id === form?.table_id) ||
      (r.relationship_type === 'one_to_many' && r.from_table_id === form?.table_id)
    return formIsParent
  })

  // ── DataGrid attachments — replaces the old child_sections feature ─────────
  // Form authors attach a DataGrid per relationship; the form renderer
  // embeds the grid scoped to the parent record.
  const attachments: DataGridAttachment[] = (form?.data_grid_attachments as DataGridAttachment[] | undefined) ?? []

  // All grids in this app — filtered per-relationship in the picker UI.
  const { data: allDataGrids = [] } = useQuery({
    queryKey: ['data-grids', orgId, appId],
    queryFn: () => dataGridsApi.list(appId!),
    enabled: !!appId,
    staleTime: 60_000,
  })

  // Resolve relationship → child table id. With the new permissive filter
  // above, the child side is simply "whichever side isn't this form's table".
  const childTableIdOf = (rel: TableRelationship): string =>
    rel.from_table_id === form?.table_id ? rel.to_table_id : rel.from_table_id

  const saveAttachments = (next: DataGridAttachment[]) => {
    updateFormMutation.mutate({ data_grid_attachments: next })
  }

  const setRelationshipGrid = (rel: TableRelationship, gridId: string | null) => {
    const existingIdx = attachments.findIndex((a) => a.relationship_id === rel.id)
    if (!gridId) {
      if (existingIdx === -1) return
      saveAttachments(attachments.filter((_, i) => i !== existingIdx))
      return
    }
    if (existingIdx >= 0) {
      saveAttachments(attachments.map((a, i) => i === existingIdx ? { ...a, data_grid_id: gridId } : a))
      return
    }
    saveAttachments([...attachments, {
      id: crypto.randomUUID(),
      relationship_id: rel.id,
      data_grid_id: gridId,
      tab_index: null,
    }])
  }

  const updateAttachmentLabel = (id: string, label: string) => {
    saveAttachments(attachments.map((a) => a.id === id ? { ...a, label: label || null } : a))
  }

  // Where a child grid's rows open — a record page for the child table, so a
  // line that has lines of its own can be drilled into.
  const { data: appPages = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })
  // Only RECORD pages for the child table can show the clicked row: a page
  // whose form widget reads ?record= and is a form on that table.
  const { data: appForms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })
  const recordPagesFor = (tableId: string) => {
    const formTable = new Map(appForms.map((f) => [f.id, f.table_id]))
    return appPages.filter((pg) => {
      const formId = recordPageFormId(pg.layout)
      return !!formId && formTable.get(formId) === tableId
    })
  }
  const updateAttachmentRecordPage = (id: string, pageId: string) => {
    saveAttachments(attachments.map((a) => a.id === id ? { ...a, record_page_id: pageId || null } : a))
  }

  const removeAttachment = (id: string) => {
    saveAttachments(attachments.filter((a) => a.id !== id))
  }

  // Filter the visible form fields to the currently selected tab. When tabs
  // are configured but the user hasn't picked one (ALL_TAB_KEY) we show
  // everything — useful for forms that have lingering "unassigned" fields.
  const visibleTabFields = (() => {
    if (!hasTabs || selectedTabKey === ALL_TAB_KEY) return sortedFormFields
    const tabIdx = Number(selectedTabKey)
    if (Number.isNaN(tabIdx)) return sortedFormFields
    return sortedFormFields.filter((ff) => (ff.step_number ?? 0) === tabIdx)
  })()

  const visibleAttachments = (() => {
    if (!hasTabs || selectedTabKey === ALL_TAB_KEY) return attachments
    const tabIdx = Number(selectedTabKey)
    if (Number.isNaN(tabIdx)) return attachments
    return attachments.filter((a) => (a.tab_index ?? null) === tabIdx)
  })()

  // Persist a single field's tab assignment (and bump display_order to the end
  // of the destination tab so it visually lands there). Cache is updated
  // optimistically so the field hops to the new tab without waiting for the
  // round-trip refetch.
  const moveFieldToTab = useCallback((ff: FormField, tabIdx: number) => {
    if ((ff.step_number ?? 0) === tabIdx) return
    const destFields = formFields.filter((f) => (f.step_number ?? 0) === tabIdx)
    const newOrder = destFields.reduce((m, f) => Math.max(m, f.display_order), -1) + 1
    qc.setQueryData<FormField[]>(['form-fields', formId], (prev) =>
      (prev ?? []).map((f) => f.id === ff.id ? { ...f, step_number: tabIdx, display_order: newOrder } : f),
    )
    formsApi
      .updateField(orgId!, appId!, ff.id, { step_number: tabIdx, display_order: newOrder })
      .then(() => qc.invalidateQueries({ queryKey: ['form-fields', formId] }))
      .catch(() => qc.invalidateQueries({ queryKey: ['form-fields', formId] }))
  }, [formFields, orgId, appId, formId, qc])

  const moveAttachmentToTab = useCallback((attachmentId: string, tabIdx: number | null) => {
    const next = attachments.map((a) => a.id === attachmentId ? { ...a, tab_index: tabIdx } : a)
    updateFormMutation.mutate({ data_grid_attachments: next })
  }, [attachments, updateFormMutation])

  // Reorder fields *within the current tab*. Other tabs' fields keep their
  // slots in the global ordering; we just swap which field sits in each slot
  // among the ones currently visible.
  const reorderWithinTab = useCallback((reorderedTabFields: FormField[]) => {
    const tabIds = new Set(reorderedTabFields.map((f) => f.id))
    const newGlobal: FormField[] = []
    let ri = 0
    for (const f of sortedFormFields) {
      if (tabIds.has(f.id)) {
        newGlobal.push(reorderedTabFields[ri++])
      } else {
        newGlobal.push(f)
      }
    }
    const withOrder = newGlobal.map((f, i) => ({ ...f, display_order: i }))
    qc.setQueryData(['form-fields', formId], withOrder)
    const updates = withOrder
      .map((f) => ({ id: f.id, display_order: f.display_order }))
      .filter((u, i) => sortedFormFields[i]?.id !== u.id)
    reorderMutation.mutate(updates)
  }, [sortedFormFields, formId, qc, reorderMutation])

  const handleDragEnd = useCallback((event: DragEndEvent) => {
    const { active, over } = event
    if (!over) return
    const activeId = String(active.id)
    const overId = String(over.id)

    // Dropped onto a tab in the sidebar → reassign field or child section.
    if (overId.startsWith('tab-')) {
      const tabIdx = Number(overId.slice(4))
      if (Number.isNaN(tabIdx)) return
      if (activeId.startsWith('attach-')) {
        const attachmentId = activeId.slice('attach-'.length)
        moveAttachmentToTab(attachmentId, tabIdx)
        return
      }
      const ff = formFields.find((f) => f.id === activeId)
      if (ff) moveFieldToTab(ff, tabIdx)
      return
    }

    // Otherwise sort within the current tab's visible field list.
    if (activeId === overId) return
    const oldIndex = visibleTabFields.findIndex((ff) => ff.id === activeId)
    const newIndex = visibleTabFields.findIndex((ff) => ff.id === overId)
    if (oldIndex === -1 || newIndex === -1) return
    reorderWithinTab(arrayMove(visibleTabFields, oldIndex, newIndex))
  }, [formFields, visibleTabFields, moveFieldToTab, moveAttachmentToTab, reorderWithinTab])

  // ── Tab CRUD ──────────────────────────────────────────────────────────────

  const addTab = () => {
    const newTabs = [...tabs, { id: crypto.randomUUID(), label: `Tab ${tabs.length + 1}` }]
    updateFormMutation.mutate({ steps_config: newTabs })
    setSelectedTabKey(String(newTabs.length - 1))
  }

  const updateTabLabel = (idx: number, label: string) => {
    const newTabs = tabs.map((t, i) => i === idx ? { ...t, label } : t)
    updateFormMutation.mutate({ steps_config: newTabs })
  }

  // Delete a tab. Fields previously on that tab fall back to tab 0 (or 0 if
  // it was the only tab — they'll be visible once tabs are re-added).
  // Fields on later tabs shift down by one to keep indices contiguous.
  const removeTab = (idx: number) => {
    const newTabs = tabs.filter((_, i) => i !== idx)

    const fieldUpdates: { id: string; step_number: number }[] = []
    for (const ff of formFields) {
      const cur = ff.step_number ?? 0
      if (cur === idx) fieldUpdates.push({ id: ff.id, step_number: 0 })
      else if (cur > idx) fieldUpdates.push({ id: ff.id, step_number: cur - 1 })
    }

    const newAttachments = attachments.map((a) => {
      const cur = a.tab_index ?? null
      if (cur === idx) return { ...a, tab_index: null }
      if (cur != null && cur > idx) return { ...a, tab_index: cur - 1 }
      return a
    })

    updateFormMutation.mutate({
      steps_config: newTabs,
      data_grid_attachments: newAttachments,
    })

    if (fieldUpdates.length > 0) {
      Promise.all(
        fieldUpdates.map((u) => formsApi.updateField(orgId!, appId!, u.id, { step_number: u.step_number })),
      ).then(() => qc.invalidateQueries({ queryKey: ['form-fields', formId] }))
    }

    // Keep the selected tab pointing at something sensible.
    if (selectedTabKey === String(idx)) {
      setSelectedTabKey(newTabs.length > 0 ? '0' : ALL_TAB_KEY)
    } else {
      const cur = Number(selectedTabKey)
      if (!Number.isNaN(cur) && cur > idx) setSelectedTabKey(String(cur - 1))
    }
  }

  // Each left pane is built once here and rendered in exactly one active
  // placement (inline column or drawer) per breakpoint — never both at once,
  // so the DroppableTab ids inside `tabsPane` stay unique for dnd-kit.
  const availableFieldsPane = (
    <>
      <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Available Fields</p>

      {/* Search */}
      <div className="relative shrink-0">
        <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
        <input
          value={fieldSearch}
          onChange={(e) => setFieldSearch(e.target.value)}
          placeholder="Search fields…"
          className="w-full bg-background border border-border rounded-md pl-7 pr-7 py-1.5 text-xs text-foreground placeholder:text-muted-foreground outline-none focus:bg-surface focus:ring-1 focus:ring-ring transition-colors"
        />
        {fieldSearch && (
          <button
            onClick={() => setFieldSearch('')}
            className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
          >
            <X className="h-3 w-3" />
          </button>
        )}
      </div>

      <div className="space-y-1.5">
        {filteredAvailableFields.length === 0 ? (
          canSuggestCreate ? (
            <button
              onClick={() => createFieldMutation.mutate(fieldSearch)}
              disabled={createFieldMutation.isPending}
              className="w-full flex items-center justify-between gap-2 rounded-md border border-dashed border-primary/40 bg-primary/5 hover:bg-primary/10 hover:border-primary/60 px-3 py-2 text-left text-sm transition-colors group disabled:opacity-50"
              title="Create a new text field on the parent table and add it to this form"
            >
              <span className="flex items-center gap-2 min-w-0">
                <Plus className="h-3.5 w-3.5 text-primary shrink-0" />
                <span className="text-foreground truncate">
                  Create field <span className="font-mono text-primary">"{fieldSearch.trim()}"</span>
                </span>
              </span>
              <Badge variant="outline" className="text-[10px] font-mono shrink-0">text</Badge>
            </button>
          ) : (
            <p className="text-sm text-muted-foreground text-center py-6">
              {trimmedSearch
                ? 'No matches'
                : (addedFieldIds.size > 0 ? 'All fields added' : 'No fields available')}
            </p>
          )
        ) : (
          filteredAvailableFields.map((f) => (
            <button key={f.id} onClick={() => addFieldMutation.mutate(f.id)} disabled={addFieldMutation.isPending}
              className="w-full flex items-center justify-between gap-2 rounded-md border border-border bg-surface px-3 py-2 text-left text-sm hover:border-primary/50 hover:bg-primary/5 transition-colors group">
              <span className="flex items-center gap-2 min-w-0">
                <span className="text-foreground truncate">{f.label || f.name}</span>
                <Badge variant="outline" className="text-[10px] font-mono shrink-0">{f.field_type}</Badge>
              </span>
              <Plus className="h-3.5 w-3.5 text-muted-foreground/40 group-hover:text-primary shrink-0" />
            </button>
          ))
        )}
      </div>

      {createFieldMutation.isError && (
        <p className="text-[11px] text-destructive">
          {(createFieldMutation.error as Error)?.message ?? 'Could not create field.'}
        </p>
      )}
    </>
  )

  const tabsPane = (
    <>
      <div className="flex items-center justify-between">
        <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Tabs</p>
        <button
          onClick={addTab}
          className="text-[11px] text-primary hover:underline inline-flex items-center gap-1"
          title="Add a new tab"
        >
          <Plus className="h-3 w-3" /> Add
        </button>
      </div>

      {!hasTabs ? (
        <div className="rounded-md border border-dashed border-border px-3 py-4 text-center">
          <p className="text-xs text-muted-foreground mb-2">
            No tabs yet. Tabs help organise large forms — drag fields and child tables onto a tab to group them.
          </p>
          <Button variant="outline" size="sm" onClick={addTab} className="w-full">
            <Plus className="h-3.5 w-3.5" /> Add first tab
          </Button>
        </div>
      ) : (
        <div className="space-y-1.5">
          {/* "All" virtual tab */}
          <button
            onClick={() => setSelectedTabKey(ALL_TAB_KEY)}
            className={`w-full flex items-center justify-between gap-2 rounded-md px-3 py-2 text-left text-xs transition-colors ${
              selectedTabKey === ALL_TAB_KEY
                ? 'bg-primary/10 text-primary border border-primary/30'
                : 'text-muted-foreground hover:text-foreground hover:bg-muted/40 border border-transparent'
            }`}
          >
            <span className="flex items-center gap-1.5">
              <Layers className="h-3.5 w-3.5 shrink-0" />
              <span className="font-medium">All fields</span>
            </span>
            <span className="text-[10px] text-muted-foreground">
              {sortedFormFields.length}
            </span>
          </button>

          {tabs.map((tab, idx) => {
            const fieldCount = sortedFormFields.filter((ff) => (ff.step_number ?? 0) === idx).length
            const childCount = attachments.filter((a) => (a.tab_index ?? null) === idx).length
            return (
              <DroppableTab
                key={tab.id}
                tab={tab}
                index={idx}
                fieldCount={fieldCount}
                childCount={childCount}
                selected={selectedTabKey === String(idx)}
                onSelect={() => setSelectedTabKey(String(idx))}
                onRename={(label) => updateTabLabel(idx, label)}
                onDelete={() => removeTab(idx)}
              />
            )
          })}
        </div>
      )}
    </>
  )

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-6">
        <button onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/forms`)} className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors">
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div>
          <h1 className="text-xl font-semibold text-foreground">{form?.name ?? 'Form Builder'}</h1>
          {form?.description && <p className="text-sm text-muted-foreground mt-0.5">{form.description}</p>}
        </div>
        {table && <Badge variant="secondary" className="ml-2">{table.name}</Badge>}
        {hasTabs && <Badge variant="outline">{tabs.length} tab{tabs.length !== 1 ? 's' : ''}</Badge>}
        {attachments.length > 0 && <Badge variant="outline" className="text-info border-info/30">{attachments.length} related grid{attachments.length !== 1 ? 's' : ''}</Badge>}
        <div className="ml-auto flex items-center gap-2">
          {!isXlUp && (
            <button
              onClick={() => setDrawerOpen((o) => !o)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm font-medium text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
              title={drawerOpen ? 'Hide panels' : 'Show fields & tabs'}
            >
              <PanelLeft className="h-3.5 w-3.5" />
              Panels
            </button>
          )}
          <button
            onClick={async () => {
              try {
                const payload = await formsApi.exportForm(formId!)
                const json = JSON.stringify(payload, null, 2)
                const blob = new Blob([json], { type: 'application/json' })
                const url = URL.createObjectURL(blob)
                const safeName = (form?.name || 'form').replace(/[^a-z0-9_-]+/gi, '_').replace(/^_+|_+$/g, '') || 'form'
                const a = document.createElement('a')
                a.href = url
                a.download = `${safeName}.form.json`
                document.body.appendChild(a)
                a.click()
                document.body.removeChild(a)
                URL.revokeObjectURL(url)
              } catch (err) {
                alert('Export failed: ' + ((err as Error)?.message ?? 'unknown error'))
              }
            }}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm font-medium text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
            title="Download form as JSON"
          >
            <Download className="h-3.5 w-3.5" />
            Download
          </button>
          <button
            onClick={() => setShowSettings((p) => !p)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-md text-sm font-medium transition-colors ${showSettings ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground hover:bg-muted/50'}`}
          >
            <Settings2 className="h-3.5 w-3.5" />
            Settings
          </button>
          <button
            onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/forms/${formId}/entry`)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-primary/10 text-primary hover:bg-primary/20 text-sm font-medium transition-colors whitespace-nowrap shrink-0"
          >
            <Play className="h-3.5 w-3.5 shrink-0" />
            Preview Form
          </button>
        </div>
      </div>

      <DndContext
        sensors={sensors}
        collisionDetection={collisionDetection}
        onDragStart={() => setIsDragging(true)}
        onDragCancel={() => setIsDragging(false)}
        onDragEnd={(e) => { setIsDragging(false); handleDragEnd(e) }}
      >
      {/* Backdrop — only on small screens, and not while dragging (so a field
          can still be dropped on a tab inside the open drawer). */}
      {drawerOpen && !isXlUp && !isDragging && (
        <div className="fixed inset-0 z-30 bg-black/50" onClick={() => setDrawerOpen(false)} />
      )}

      <div className="flex gap-6 flex-1 min-h-0 relative">
        {/* Available Fields — inline column at lg+ */}
        {isLgUp && (
          <div className="flex flex-col gap-3 overflow-y-auto w-[240px] shrink-0">
            {availableFieldsPane}
          </div>
        )}

        {/* Tabs — inline column at xl+ */}
        {isXlUp && (
          <div className="flex flex-col gap-3 overflow-y-auto w-[220px] shrink-0 border-x border-border px-3">
            {tabsPane}
          </div>
        )}

        {/* Drawer — holds whatever is collapsed at the current width:
            Available Fields (<lg) and/or Tabs (<xl). */}
        {!isXlUp && (
          <aside
            className={cn(
              'fixed inset-y-0 left-0 z-40 w-72 max-w-[85vw] bg-background border-r border-border shadow-xl',
              'flex flex-col gap-4 p-4 overflow-y-auto transition-transform duration-200',
              drawerOpen ? 'translate-x-0' : '-translate-x-full',
            )}
          >
            {!isLgUp && availableFieldsPane}
            {tabsPane}
          </aside>
        )}

        {/* Center: form layout */}
        <div className="flex flex-col gap-3 min-h-0 flex-1">
          <div className="flex items-center justify-between">
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">
              {hasTabs && selectedTabKey !== ALL_TAB_KEY
                ? `${tabs[Number(selectedTabKey)]?.label ?? 'Tab'} — ${visibleTabFields.length} field${visibleTabFields.length !== 1 ? 's' : ''}`
                : `Form Layout (${sortedFormFields.length} field${sortedFormFields.length !== 1 ? 's' : ''})`}
            </p>
          </div>

          {sortedFormFields.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-border py-16 text-center">
              <p className="text-sm font-medium text-muted-foreground">No fields in this form</p>
              <p className="text-xs text-muted-foreground mt-1">Click fields on the left to add them</p>
            </div>
          ) : visibleTabFields.length === 0 ? (
            <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-border py-16 text-center">
              <p className="text-sm font-medium text-muted-foreground">No fields on this tab yet</p>
              <p className="text-xs text-muted-foreground mt-1">Drag fields onto this tab in the sidebar, or pick "All fields" to see everything</p>
            </div>
          ) : (
            <SortableContext items={visibleTabFields.map((ff) => ff.id)} strategy={verticalListSortingStrategy}>
              <div className="grid grid-cols-4 gap-2 overflow-y-auto content-start">
                {visibleTabFields.map((ff) => {
                  const tableField = table?.fields.find((f) => f.id === ff.field_id)
                  return (
                    <SortableFieldRow
                      key={ff.id}
                      ff={ff}
                      tableField={tableField}
                      allFormFields={sortedFormFields}
                      allTableFields={table?.fields ?? []}
                      orgId={orgId!}
                      appId={appId!}
                      appLookups={appLookups}
                      appTables={allTables}
                      onRemove={() => removeFieldMutation.mutate(ff.id)}
                    />
                  )
                })}
              </div>
            </SortableContext>
          )}

          {/* Child section previews — filtered to current tab; draggable to tab list */}
          {visibleAttachments.length > 0 && (
            <div className="mt-2 space-y-2">
              <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground">Related Grids</p>
              {visibleAttachments.map((attachment) => {
                const rel = childRelationships.find((r) => r.id === attachment.relationship_id)
                const childTable = rel ? allTables.find((t) => t.id === childTableIdOf(rel)) : undefined
                const displayName = attachment.label || childTable?.name || '(unknown table)'
                return (
                  <DraggableAttachment
                    key={attachment.id}
                    attachment={attachment}
                    childTableName={childTable?.name ?? '(unknown table)'}
                    fkColumn={rel?.fk_column_name ?? ''}
                    onDelete={() => {
                      if (window.confirm(`Remove the "${displayName}" related grid from this form? The underlying table and its data are not affected.`)) {
                        removeAttachment(attachment.id)
                      }
                    }}
                  />
                )
              })}
            </div>
          )}
        </div>

        {/* Right: settings panel */}
        {showSettings && (
          <div className="flex flex-col gap-4 overflow-y-auto border-l border-border pl-6 shrink-0 w-[300px]">
            {/* Tabs */}
            <div className="flex gap-1 border-b border-border pb-2 flex-wrap">
              {(['success', 'children', 'picker'] as const).map((tab) => (
                <button key={tab} onClick={() => setSettingsTab(tab)}
                  className={`px-3 py-1.5 rounded-md text-xs font-medium transition-colors ${settingsTab === tab ? 'bg-primary/10 text-primary' : 'text-muted-foreground hover:text-foreground'}`}>
                  {tab === 'success' ? 'Success Page' : tab === 'children' ? 'Related Grids' : 'Record picker'}
                </button>
              ))}
            </div>

            {/* Record picker — what the "Switch record" list shows and searches */}
            {settingsTab === 'picker' && table && (
              <RecordPickerSettings
                table={table}
                value={form?.layout_config?.picker ?? null}
                onChange={(picker) => updateFormMutation.mutate({
                  layout_config: { ...(form?.layout_config ?? {}), picker },
                })}
              />
            )}

            {/* Success page config */}
            {settingsTab === 'success' && (
              <div className="space-y-3">
                <p className="text-xs text-muted-foreground">Configure what happens after a successful submission.</p>
                <div className="grid grid-cols-3 gap-2">
                  {(['message', 'redirect', 'stay'] as const).map((type) => (
                    <button key={type}
                      onClick={() => updateFormMutation.mutate({ success_config: { ...successConfig, type } })}
                      className={`flex flex-col items-center justify-center gap-1 rounded-md border px-2 py-2 text-xs transition-colors ${successConfig.type === type ? 'border-primary bg-primary/10 text-primary font-medium' : 'border-border text-muted-foreground hover:text-foreground'}`}>
                      {type === 'message' && <CheckCircle2 className="h-3.5 w-3.5" />}
                      {type === 'redirect' && <Globe className="h-3.5 w-3.5" />}
                      {type === 'stay' && <Pencil className="h-3.5 w-3.5" />}
                      <span>{type === 'message' ? 'Message' : type === 'redirect' ? 'Redirect' : 'Stay (edit)'}</span>
                    </button>
                  ))}
                </div>
                {successConfig.type === 'message' && (
                  <Textarea
                    label="Success message"
                    value={successDraft.message}
                    onChange={(e) => setSuccessDraft((d) => ({ ...d, message: e.target.value }))}
                    onBlur={() => commitSuccessField('message')}
                    rows={3}
                    placeholder="Thank you! Your response has been recorded."
                  />
                )}
                {successConfig.type === 'redirect' && (
                  <Input
                    label="Redirect URL"
                    value={successDraft.redirect_url}
                    onChange={(e) => setSuccessDraft((d) => ({ ...d, redirect_url: e.target.value }))}
                    onBlur={() => commitSuccessField('redirect_url')}
                    placeholder="https://example.com/thank-you"
                    type="url"
                  />
                )}
                {successConfig.type === 'stay' && (
                  <p className="text-[11px] text-muted-foreground italic px-1">
                    The form stays open after Submit. New records auto-switch into edit mode so further submits update the same record instead of creating duplicates. A green "Saved" pill flashes briefly. Useful for forms used to maintain a record over time.
                  </p>
                )}
                <Input
                  label="Submit button label"
                  value={successDraft.submit_label}
                  onChange={(e) => setSuccessDraft((d) => ({ ...d, submit_label: e.target.value }))}
                  onBlur={() => commitSuccessField('submit_label')}
                  placeholder="Submit (Update in edit mode)"
                />
                <p className="text-[11px] text-muted-foreground -mt-2 px-1">
                  Override the action-button text. Leave blank to use the default — "Submit" when creating, "Update" when editing.
                </p>

                {/* Row-level / cross-field rules — bound at scope='table' so
                    they fire on every record save (form, grid, API, workflow)
                    with the full row context. Same picker the DataGrid Builder
                    uses for row-level rules; rules attached either side land
                    in the same store. */}
                {form?.table_id && (
                  <div className="mt-4 rounded-md border border-border bg-card/50 px-3 py-2.5 space-y-2">
                    <RulesPicker
                      appId={appId!}
                      scope="table"
                      scopeId={form.table_id}
                      filterTableId={form.table_id}
                      title="Row-level rules"
                    />
                    <p className="text-[10px] text-muted-foreground/70">
                      Rules attached here fire on form submission with the full
                      row context — author cross-field validations
                      (<code className="font-mono">end_date {'>'} start_date</code>)
                      that need every column, not just one. Same store as the
                      DataGrid Builder's row-level rules; rules apply to all
                      writes to this table.
                    </p>
                  </div>
                )}
              </div>
            )}

            {/* Related Grids config — one row per one-to-many relationship from
                this table. User picks which DataGrid (defined on the child
                table) to embed in the form, scoped to the parent record. */}
            {settingsTab === 'children' && (
              <div className="space-y-4">
                <p className="text-xs text-muted-foreground">
                  Embed a DataGrid for each related table. The grid renders inside the form scoped to the current parent record (FK filter is applied automatically). Available only in edit mode — users must save a record first to add related rows.
                </p>

                <div className="rounded-lg border border-border p-3 space-y-1.5">
                  <p className="text-xs font-medium text-foreground">Where related grids show</p>
                  <div className="flex gap-1.5">
                    {([
                      ['below', 'Below the details'],
                      ['tabs', 'On their own tabs'],
                    ] as const).map(([value, text]) => {
                      const current = form?.layout_config?.related === 'tabs' ? 'tabs' : 'below'
                      return (
                        <button
                          key={value}
                          type="button"
                          onClick={() => updateFormMutation.mutate({ layout_config: { ...(form?.layout_config ?? {}), related: value } })}
                          className={`h-7 px-2.5 rounded text-xs border transition-colors ${
                            current === value ? 'border-primary bg-primary/10 text-primary' : 'border-border text-muted-foreground hover:text-foreground'
                          }`}
                        >
                          {text}
                        </button>
                      )
                    })}
                  </div>
                  <p className="text-[11px] text-muted-foreground">
                    Below the details (default): the record's fields on top and its related grids underneath, on one page. Tabs that hold only a grid move below the details.
                  </p>
                </div>

                {childRelationships.length === 0 && (
                  <p className="text-xs text-muted-foreground italic">
                    No one-to-many relationships found for this table. Create one in the DB Designer first.
                  </p>
                )}

                {childRelationships.map((rel) => {
                  const childTableId = childTableIdOf(rel)
                  const childTable = allTables.find((t) => t.id === childTableId)
                  const gridsForTable = allDataGrids.filter((g) => g.table_id === childTableId)
                  const attachment = attachments.find((a) => a.relationship_id === rel.id)
                  const selectedGridId = attachment?.data_grid_id ?? ''
                  return (
                    <div key={rel.id} className="rounded-lg border border-border p-3 space-y-2">
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <Table2 className="h-3.5 w-3.5 text-info shrink-0" />
                          <span className="text-xs font-medium text-foreground truncate">{childTable?.name ?? childTableId}</span>
                          <span className="text-[10px] text-muted-foreground shrink-0">via {rel.fk_column_name}</span>
                        </div>
                        {attachment && (
                          <button
                            onClick={() => {
                              if (window.confirm(`Remove the "${attachment.label || childTable?.name || 'related'}" related grid from this form? The underlying table and its data are not affected.`)) {
                                removeAttachment(attachment.id)
                              }
                            }}
                            className="text-muted-foreground/40 hover:text-destructive shrink-0"
                            title="Remove related grid"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                      <div>
                        <p className="text-[10px] text-muted-foreground mb-1">DataGrid to embed</p>
                        {gridsForTable.length === 0 ? (
                          <p className="text-[11px] italic text-warning">
                            No DataGrid defined on {childTable?.name ?? 'this table'}. Create one under Data Grids first.
                          </p>
                        ) : (
                          <select
                            value={selectedGridId}
                            onChange={(e) => setRelationshipGrid(rel, e.target.value || null)}
                            className="w-full h-8 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                          >
                            <option value="">— none (don't show) —</option>
                            {gridsForTable.map((g) => (
                              <option key={g.id} value={g.id}>{g.name}</option>
                            ))}
                          </select>
                        )}
                      </div>
                      {attachment && (
                        <div>
                          <p className="text-[10px] text-muted-foreground mb-1">Section label (optional)</p>
                          <ChildSectionLabelInput
                            value={attachment.label ?? ''}
                            placeholder={childTable?.name ?? 'Related records'}
                            onCommit={(v) => updateAttachmentLabel(attachment.id, v)}
                          />
                        </div>
                      )}
                      {attachment && (() => {
                        const candidates = recordPagesFor(childTableId)
                        const current = attachment.record_page_id ?? ''
                        // A target set before this check (or by hand) that isn't
                        // a record page for this table stays visible, flagged,
                        // so it can be seen and replaced rather than silently lost.
                        const stray = current && !candidates.some((pg) => pg.id === current)
                          ? appPages.find((pg) => pg.id === current)
                          : undefined
                        return (
                          <div>
                            <p
                              className="text-[10px] text-muted-foreground mb-1"
                              title="Clicking a row opens this page with that row's record (?record=<row id>)"
                            >
                              Rows open on
                            </p>
                            <select
                              value={current}
                              onChange={(e) => updateAttachmentRecordPage(attachment.id, e.target.value)}
                              className="w-full h-8 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
                            >
                              <option value="">Default (record details panel)</option>
                              {candidates.map((pg) => (
                                <option key={pg.id} value={pg.id}>{pg.name}</option>
                              ))}
                              {stray && (
                                <option value={stray.id}>{stray.name} (not a {childTable?.name ?? 'record'} record page)</option>
                              )}
                            </select>
                            {candidates.length === 0 && (
                              <p className="mt-1 text-[10px] text-muted-foreground">
                                {childTable?.name ?? 'This table'} has no record page yet. Ask the App Builder to
                                “build a record page for {childTable?.name ?? 'it'}” — it wires these rows to it.
                              </p>
                            )}
                            {stray && (
                              <p className="mt-1 text-[10px] text-warning">
                                “{stray.name}” doesn’t open {childTable?.name ?? 'these'} records, so the clicked row won’t show. Pick a record page.
                              </p>
                            )}
                          </div>
                        )
                      })()}
                    </div>
                  )
                })}
              </div>
            )}
          </div>
        )}
      </div>
      </DndContext>
    </div>
  )
}

// ── Tab sidebar item: a droppable tab with inline rename + delete ────────────

function DroppableTab({
  tab,
  index,
  fieldCount,
  childCount,
  selected,
  onSelect,
  onRename,
  onDelete,
}: {
  tab: FormTab
  index: number
  fieldCount: number
  childCount: number
  selected: boolean
  onSelect: () => void
  onRename: (label: string) => void
  onDelete: () => void
}) {
  const { isOver, setNodeRef } = useDroppable({ id: `tab-${index}` })
  const [editing, setEditing] = useState(false)
  const [draftLabel, setDraftLabel] = useState(tab.label)

  useEffect(() => { setDraftLabel(tab.label) }, [tab.label])

  const commit = () => {
    setEditing(false)
    const next = draftLabel.trim()
    if (next && next !== tab.label) onRename(next)
    else setDraftLabel(tab.label)
  }

  return (
    <div
      ref={setNodeRef}
      className={`group rounded-md transition-colors border px-3 py-2 ${
        isOver
          ? 'border-primary bg-primary/10'
          : selected
            ? 'border-primary/30 bg-primary/5'
            : 'border-transparent hover:bg-muted/40'
      }`}
    >
      <div className="flex items-center gap-2">
        {editing ? (
          <input
            autoFocus
            value={draftLabel}
            onChange={(e) => setDraftLabel(e.target.value)}
            onBlur={commit}
            onKeyDown={(e) => {
              if (e.key === 'Enter') commit()
              if (e.key === 'Escape') { setDraftLabel(tab.label); setEditing(false) }
            }}
            className="flex-1 h-6 text-xs bg-background border border-border rounded px-1.5 text-foreground focus:outline-none focus:ring-1 focus:ring-primary"
          />
        ) : (
          <button
            onClick={onSelect}
            onDoubleClick={() => setEditing(true)}
            className={`flex-1 text-left text-xs font-medium truncate ${selected ? 'text-primary' : 'text-foreground'}`}
            title="Click to select tab, double-click to rename"
          >
            {tab.label}
          </button>
        )}
        <button
          onClick={() => setEditing(true)}
          className="opacity-0 group-hover:opacity-100 transition-opacity text-muted-foreground/60 hover:text-foreground"
          title="Rename tab"
        >
          <Check className="h-3 w-3" />
        </button>
        <button
          onClick={onDelete}
          className="opacity-0 group-hover:opacity-100 transition-opacity text-muted-foreground/60 hover:text-destructive"
          title="Delete tab"
        >
          <Trash2 className="h-3 w-3" />
        </button>
      </div>
      <div className="flex items-center gap-2 mt-0.5 text-[10px] text-muted-foreground">
        <span>{fieldCount} field{fieldCount !== 1 ? 's' : ''}</span>
        {childCount > 0 && <span>· {childCount} child</span>}
      </div>
    </div>
  )
}

// ── Draggable DataGrid attachment summary block (in the layout column) ─────

function DraggableAttachment({
  attachment, childTableName, fkColumn, onDelete,
}: { attachment: DataGridAttachment; childTableName: string; fkColumn: string; onDelete: () => void }) {
  const { attributes, listeners, setNodeRef, transform, isDragging } = useDraggable({
    id: `attach-${attachment.id}`,
  })
  const style = {
    transform: CSS.Translate.toString(transform),
    opacity: isDragging ? 0.4 : 1,
  }
  return (
    <div
      ref={setNodeRef}
      style={style}
      className={`rounded-lg border px-4 py-3 ${isDragging ? 'border-primary/50 bg-primary/5' : 'border-info/20 bg-info/5'}`}
    >
      <div className="flex items-center gap-2">
        <button
          {...attributes}
          {...listeners}
          className="cursor-grab active:cursor-grabbing text-muted-foreground/40 hover:text-muted-foreground touch-none"
          title="Drag onto a tab to assign"
        >
          <GripVertical className="h-3.5 w-3.5" />
        </button>
        <Table2 className="h-3.5 w-3.5 text-info shrink-0" />
        <span className="text-sm font-medium text-foreground">{attachment.label || childTableName}</span>
        <span className="text-[10px] text-muted-foreground ml-auto">via {fkColumn}</span>
        <button
          onClick={onDelete}
          className="text-muted-foreground/40 hover:text-destructive shrink-0"
          title="Remove related grid"
        >
          <Trash2 className="h-3.5 w-3.5" />
        </button>
      </div>
    </div>
  )
}


// ── Record picker settings ("Switch record") ─────────────────────────────────

const PICKER_SKIP_TYPES = new Set(['file', 'svg', 'rich_text', 'relation', 'multi_select', 'uuid', 'json'])
const PICKER_TEXT_TYPES = new Set([
  'text', 'email', 'url', 'phone', 'textarea', 'string', 'varchar', 'long_text', 'select', 'sequence', 'lookup',
])

function RecordPickerSettings({ table, value, onChange }: {
  table: Table
  value: RecordPickerConfig | null
  onChange: (picker: RecordPickerConfig | null) => void
}) {
  // Columns that can name or describe a record — no system, id or link columns.
  const cols = table.fields
    .filter((f) => !f.is_system && !isIdColumn(f) && !PICKER_SKIP_TYPES.has(f.field_type))
    .sort((a, b) => a.display_order - b.display_order)
  const label = (f: { name: string; label?: string | null }) => f.label || humanizeColumnName(f.name)
  const auto = titleColumn(table)
  const details = value?.detail_fields ?? []
  const search = value?.search_fields ?? []
  const set = (patch: Partial<RecordPickerConfig>) => onChange({ ...(value ?? {}), ...patch })
  const setDetail = (i: number, name: string) => {
    const next = [...details]
    next[i] = name
    set({ detail_fields: next.filter(Boolean).slice(0, 3) })
  }
  const toggleSearch = (name: string) =>
    set({ search_fields: search.includes(name) ? search.filter((n) => n !== name) : [...search, name] })
  const selectCls = 'w-full h-8 text-xs bg-background border border-border rounded-md px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary'

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        What the <span className="font-medium text-foreground">Switch record</span> list in this form&apos;s header shows
        for each record, and which columns its search box matches. Search ignores upper/lower case.
      </p>

      <div>
        <p className="text-[10px] text-muted-foreground mb-1">Title — names each record</p>
        <select value={value?.title_field ?? ''} onChange={(e) => set({ title_field: e.target.value || null })} className={selectCls}>
          <option value="">Table&apos;s title column{auto ? ` (${label(auto)})` : ''}</option>
          {cols.map((f) => <option key={f.id} value={f.name}>{label(f)}</option>)}
        </select>
      </div>

      <div>
        <p className="text-[10px] text-muted-foreground mb-1">Details — up to 3 values under the title</p>
        <div className="space-y-1.5">
          {[0, 1, 2].map((i) => (
            <select key={i} value={details[i] ?? ''} onChange={(e) => setDetail(i, e.target.value)} className={selectCls}
              disabled={i > details.length}>
              <option value="">{i === 0 && !details.length ? 'Automatic (next columns in table order)' : '—'}</option>
              {cols.map((f) => <option key={f.id} value={f.name}>{label(f)}</option>)}
            </select>
          ))}
        </div>
      </div>

      <div>
        <p className="text-[10px] text-muted-foreground mb-1">
          Search matches {search.length ? 'these columns' : 'every text column (none ticked)'}
        </p>
        <div className="max-h-48 overflow-y-auto rounded-md border border-border p-2 space-y-1">
          {cols.map((f) => (
            <label key={f.id} className="flex items-center gap-2 text-xs text-foreground">
              <input type="checkbox" checked={search.includes(f.name)} onChange={() => toggleSearch(f.name)} />
              {label(f)}
              {!PICKER_TEXT_TYPES.has(f.field_type) && (
                <span className="text-[10px] text-muted-foreground">({f.field_type})</span>
              )}
            </label>
          ))}
        </div>
      </div>

      {value && (
        <button type="button" onClick={() => onChange(null)} className="text-xs text-muted-foreground hover:text-foreground underline">
          Reset to automatic
        </button>
      )}
    </div>
  )
}
