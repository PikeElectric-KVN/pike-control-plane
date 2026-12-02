import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams, useNavigate } from 'react-router-dom'
import { useState, useEffect, useMemo, useRef } from 'react'
import { ArrowLeft, Save, Plus, X, GripVertical, KanbanSquare, Search } from 'lucide-react'
import {
  DndContext, DragOverlay, closestCenter, PointerSensor, KeyboardSensor,
  useSensor, useSensors, useDroppable,
  type DragEndEvent, type DragStartEvent,
} from '@dnd-kit/core'
import {
  SortableContext, sortableKeyboardCoordinates, verticalListSortingStrategy,
  useSortable, arrayMove,
} from '@dnd-kit/sortable'
import { CSS } from '@dnd-kit/utilities'
import { reportsApi } from '@/api/reports'
import { tablesApi } from '@/api/tables'
import { formsApi } from '@/api/forms'
import { lookupsApi } from '@/api/lookups'
import { FormPopupModal } from '@/components/tables/FormPopupModal'
import { usersApi } from '@/api/users'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'
import { cn } from '@/utils/cn'
import { UserDisplay, UserPickerCell } from '@/components/ui/UserPickerCell'
import { RelationDisplay, RelationPickerCell } from '@/components/ui/RelationPickerCell'
import { GlobalFilterPanel, useScopeChain } from '@/components/ui/GlobalFilterPanel'

// ── Types ─────────────────────────────────────────────────────────────────────

export interface KanbanConfig {
  table_id: string
  column_field: string
  title_field: string
  column_order: string[]
  secondary_fields: string[]
  card_order?: Record<string, string[]>
  fields_layout?: Record<string, 'wide' | 'narrow'>  // field name → span
  column_height?: 'compact' | 'standard' | 'tall' | 'full'
  add_form_id?: string  // form to open when clicking "+ Add card"
  // Index signature so KanbanConfig is assignable to Report.config
  // (`Record<string, unknown>`). Same pattern as ChartConfig in
  // src/types/report.ts.
  [key: string]: unknown
}

// ── Lane colours ──────────────────────────────────────────────────────────────

const LANE_BORDER = [
  'border-t-[3px] border-t-[hsl(var(--accent))]',
  'border-t-[3px] border-t-[hsl(var(--success))]',
  'border-t-[3px] border-t-[hsl(var(--warning))]',
  'border-t-[3px] border-t-[hsl(var(--info))]',
  'border-t-[3px] border-t-[hsl(var(--destructive))]',
]

// ── Draggable card ────────────────────────────────────────────────────────────

type FieldMeta = Record<string, { field_type: string; related_table_id?: string | null; linked_form_id?: string | null }>

function SecondaryValue({ sf, value, fieldMeta, orgId }: { sf: string; value: unknown; fieldMeta?: FieldMeta; orgId?: string }) {
  const meta = fieldMeta?.[sf]
  if (meta?.field_type === 'user' && orgId && value) {
    return <UserDisplay orgId={orgId} userId={String(value)} />
  }
  if (meta?.field_type === 'relation' && orgId && meta.related_table_id && value) {
    return <RelationDisplay orgId={orgId} relatedTableId={meta.related_table_id} recordId={String(value)} />
  }
  return <>{String(value)}</>
}

// ── Card edit modal ───────────────────────────────────────────────────────────

const READONLY_TYPES = new Set(['formula', 'lookup', 'id'])

// Inline pickers (no createPortal) safe to use inside Radix Dialog modals.
// Portal-based pickers fail in modals because Radix intercepts pointer events
// on content outside its Dialog DOM tree.

function InlineUserPicker({ orgId, value, onChange }: { orgId: string; value: string; onChange: (id: string) => void }) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const inputCls = 'w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'

  const { data: results = [] } = useQuery({
    queryKey: ['org-member-search', orgId, query],
    queryFn: () => usersApi.searchOrgMembers(orgId, query),
    enabled: open,
    staleTime: 30_000,
  })

  return (
    <div className="relative">
      {value && <div className="mb-1"><UserDisplay orgId={orgId} userId={value} /></div>}
      <input
        type="text"
        value={query}
        onChange={(e) => { setQuery(e.target.value); setOpen(true) }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        placeholder={value ? 'Change user…' : 'Search users…'}
        className={inputCls}
      />
      {open && results.length > 0 && (
        <div className="absolute top-full left-0 right-0 z-10 mt-0.5 rounded-md border border-border bg-surface shadow-lg max-h-48 overflow-y-auto">
          {results.map((u) => (
            <button
              key={u.id}
              type="button"
              onMouseDown={(e) => { e.preventDefault(); onChange(u.id); setQuery(''); setOpen(false) }}
              className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-muted/40 text-left"
            >
              <span className="truncate font-medium text-foreground">{u.full_name || u.email}</span>
              {u.full_name && <span className="truncate text-muted-foreground/60 text-[10px]">{u.email}</span>}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}

function InlineRelationPicker({ orgId, relatedTableId, value, onChange }: { orgId: string; relatedTableId: string; value: string; onChange: (id: string) => void }) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const inputCls = 'w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'

  const { data: tableInfo } = useQuery({
    queryKey: ['table', relatedTableId],
    queryFn: () => tablesApi.get(orgId, relatedTableId),
    staleTime: 300_000,
  })
  const lf = tableInfo?.fields.find((f) => !f.is_system && !f.is_primary_key && f.field_type !== 'formula')?.name

  const { data: results } = useQuery({
    queryKey: ['relation-search', relatedTableId, lf, query],
    queryFn: () => tablesApi.listRecords(orgId, relatedTableId, {
      ...(query && lf ? { filter_col: lf, filter_val: query } : {}),
      page_size: 20,
    }),
    enabled: open && !!tableInfo,
    staleTime: 15_000,
  })

  return (
    <div className="relative">
      {value && <div className="mb-1"><RelationDisplay orgId={orgId} relatedTableId={relatedTableId} recordId={value} /></div>}
      <input
        type="text"
        value={query}
        onChange={(e) => { setQuery(e.target.value); setOpen(true) }}
        onFocus={() => setOpen(true)}
        onBlur={() => setTimeout(() => setOpen(false), 150)}
        placeholder={value ? 'Change record…' : 'Search records…'}
        className={inputCls}
      />
      {open && (results?.items?.length ?? 0) > 0 && (
        <div className="absolute top-full left-0 right-0 z-10 mt-0.5 rounded-md border border-border bg-surface shadow-lg max-h-48 overflow-y-auto">
          {results!.items.map((r) => {
            const label = lf && r[lf] != null ? String(r[lf]) : String(r['id']).slice(0, 8)
            return (
              <button
                key={String(r['id'])}
                type="button"
                onMouseDown={(e) => { e.preventDefault(); onChange(String(r['id'])); setQuery(''); setOpen(false) }}
                className="w-full px-3 py-2 text-xs hover:bg-muted/40 text-left text-foreground truncate"
              >
                {label}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

function FieldEditor({
  field, value, meta, orgId, onChange,
}: {
  field: string
  value: unknown
  meta?: { field_type: string; related_table_id?: string | null }
  orgId: string
  onChange: (val: unknown) => void
}) {
  const ft = meta?.field_type ?? 'text'
  const cls = 'w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring'

  if (READONLY_TYPES.has(ft)) {
    return <p className="text-xs text-muted-foreground px-2 py-1.5 rounded-md bg-muted/50">{value != null ? String(value) : '—'}</p>
  }
  if (ft === 'user') {
    return <InlineUserPicker orgId={orgId} value={String(value ?? '')} onChange={onChange} />
  }
  if (ft === 'relation' && meta?.related_table_id) {
    return <InlineRelationPicker orgId={orgId} relatedTableId={meta.related_table_id} value={String(value ?? '')} onChange={onChange} />
  }
  if (ft === 'boolean') {
    return (
      <input type="checkbox" checked={!!value} onChange={(e) => onChange(e.target.checked)}
        className="h-4 w-4 rounded accent-primary" />
    )
  }
  const inputType = ft === 'date' ? 'date' : (ft === 'datetime' || ft === 'timestamp') ? 'datetime-local' : ['number', 'integer', 'float', 'decimal'].includes(ft) ? 'number' : ft === 'email' ? 'email' : ft === 'phone' ? 'tel' : 'text'
  return (
    <input
      type={inputType}
      className={cls}
      value={value != null ? String(value) : ''}
      onChange={(e) => onChange(e.target.value)}
    />
  )
}

function CardEditModal({
  record, titleField, columnField, secondaryFields, fieldMeta, orgId, onSave, onClose,
}: {
  record: Record<string, unknown>
  titleField: string
  columnField: string
  secondaryFields: string[]
  fieldMeta?: FieldMeta
  orgId: string
  onSave: (changes: Record<string, unknown>) => void
  onClose: () => void
}) {
  // columnField first so users can re-assign, then title, then secondary fields
  const editableFields = [...new Set([columnField, titleField, ...secondaryFields])]
  const [values, setValues] = useState<Record<string, unknown>>(() => {
    const init: Record<string, unknown> = {}
    for (const f of editableFields) init[f] = record[f] ?? ''
    return init
  })

  return (
    <Modal open onClose={onClose} title="Edit record" size="sm">
      <div className="space-y-3">
        {editableFields.map((field) => (
          <div key={field} className="space-y-1">
            <label className="text-xs font-medium text-foreground">{field}</label>
            <FieldEditor
              field={field}
              value={values[field]}
              meta={fieldMeta?.[field]}
              orgId={orgId}
              onChange={(v) => setValues((p) => ({ ...p, [field]: v }))}
            />
          </div>
        ))}
        <div className="flex justify-end gap-2 pt-2 border-t border-border">
          <Button variant="ghost" size="sm" onClick={onClose}>Cancel</Button>
          <Button size="sm" onClick={() => { onSave(values); onClose() }}>Save</Button>
        </div>
      </div>
    </Modal>
  )
}

// ── Draggable card ────────────────────────────────────────────────────────────

function DraggableCard({
  card, titleField, secondaryFields, columnValue, isPreview, fieldMeta, orgId, onEdit, onOpenForm, onOpenRecord, onOpenDetail, editFormId, fieldsLayout,
}: {
  card: Record<string, unknown>
  titleField: string
  secondaryFields: string[]
  columnValue: string
  isPreview: boolean
  fieldMeta?: FieldMeta
  orgId?: string
  onEdit?: (record: Record<string, unknown>) => void
  onOpenForm?: (formId: string, recordId: string) => void
  /** Navigate to this card's own record screen. Wins over the form popup when
   *  the host configured a record page — a whole screen beats a modal. */
  onOpenRecord?: (recordId: string) => void
  onOpenDetail?: (recordId: string) => void
  editFormId?: string
  fieldsLayout?: Record<string, 'wide' | 'narrow'>
}) {
  const id = String(card['id'] ?? '')
  const title = card[titleField] != null ? String(card[titleField]) : '(untitled)'
  const titleLinkedFormId = fieldMeta?.[titleField]?.linked_form_id
  const effectiveFormId = titleLinkedFormId ?? editFormId
  // Most specific first: a record page the author configured, then the field's
  // own linked form, then the generic detail panel.
  const openCard = isPreview
    ? undefined
    : onOpenRecord
      ? () => onOpenRecord(id)
      : (effectiveFormId && onOpenForm)
        ? () => onOpenForm(effectiveFormId, id)
        : onOpenDetail
          ? () => onOpenDetail(id)
          : undefined

  const { attributes, listeners, setNodeRef, setActivatorNodeRef, isDragging, transform, transition } = useSortable({
    id,
    data: { type: 'card', columnValue, record: card },
    disabled: isPreview,
  })

  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition, opacity: isDragging ? 0.25 : 1 }}
      className="rounded-md border border-border bg-card shadow-sm flex items-stretch group"
      {...attributes}
    >
      {/* Drag handle */}
      {!isPreview && (
        <div
          ref={setActivatorNodeRef}
          {...listeners}
          className="flex items-center px-1.5 text-muted-foreground/30 hover:text-muted-foreground/60 cursor-grab active:cursor-grabbing shrink-0"
        >
          <GripVertical className="h-3.5 w-3.5" />
        </div>
      )}
      {/* Card body */}
      <div
        className={cn(
          'flex-1 px-2 py-2 space-y-1 min-w-0',
          openCard && 'cursor-pointer hover:bg-muted/20 rounded-r-md',
        )}
        onClick={openCard}
      >
        {openCard ? (
          <button
            type="button"
            onClick={(e) => { e.stopPropagation(); openCard() }}
            className="text-accent hover:underline text-xs font-medium leading-snug text-left w-full truncate"
          >
            {title}
          </button>
        ) : (
          <p className="text-xs font-medium text-foreground leading-snug">{title}</p>
        )}
        {secondaryFields.length > 0 && (
          <div className="grid grid-cols-2 gap-x-2 gap-y-0.5">
            {secondaryFields.map((sf) => {
              const sfLinkedFormId = fieldMeta?.[sf]?.linked_form_id
              return card[sf] != null && card[sf] !== '' ? (
                <div key={sf} className={cn('flex items-center gap-1 min-w-0 text-[11px] text-muted-foreground', fieldsLayout?.[sf] === 'narrow' ? 'col-span-1' : 'col-span-2')}>
                  <span className="text-muted-foreground/50 shrink-0">{sf}:</span>
                  <span className="truncate">
                    {sfLinkedFormId && onOpenForm ? (
                      <button
                        type="button"
                        onClick={(e) => { e.stopPropagation(); if (!isPreview) onOpenForm(sfLinkedFormId, id) }}
                        className="text-accent hover:underline text-left truncate"
                      >
                        {String(card[sf])}
                      </button>
                    ) : (
                      <SecondaryValue sf={sf} value={card[sf]} fieldMeta={fieldMeta} orgId={orgId} />
                    )}
                  </span>
                </div>
              ) : null
            })}
          </div>
        )}
      </div>
    </div>
  )
}

// ── Card ghost (DragOverlay) ───────────────────────────────────────────────────

function CardGhost({ title, secondaryData }: { title: string; secondaryData: { key: string; value: string }[] }) {
  return (
    <div className="rounded-md border border-primary/50 bg-card px-3 py-2 space-y-1 shadow-xl ring-2 ring-primary/30 rotate-2 w-60 cursor-grabbing">
      <p className="text-xs font-medium text-foreground leading-snug select-none">{title}</p>
      {secondaryData.map(({ key, value }) => (
        <p key={key} className="text-[11px] text-muted-foreground truncate">
          <span className="text-muted-foreground/50">{key}: </span>{value}
        </p>
      ))}
    </div>
  )
}

// ── Droppable column ──────────────────────────────────────────────────────────

function DroppableColumn({
  col, idx, cards, colField, titleField, secondaryFields, isPreview, onAddCard, onAddViaForm, columnLabels, fieldMeta, orgId, onEditRecord, onOpenForm, onOpenRecord, onOpenDetail, editFormId, fieldsLayout, columnHeight, fillHeight, onSelect, selected,
}: {
  col: string
  idx: number
  cards: Record<string, unknown>[]
  colField: string
  titleField: string
  secondaryFields: string[]
  isPreview: boolean
  onAddCard?: (col: string) => void
  onAddViaForm?: (col: string) => void
  columnLabels?: Record<string, string>
  fieldMeta?: FieldMeta
  orgId?: string
  onEditRecord?: (record: Record<string, unknown>) => void
  onOpenForm?: (formId: string, recordId: string) => void
  onOpenRecord?: (recordId: string) => void
  onOpenDetail?: (recordId: string) => void
  editFormId?: string
  fieldsLayout?: Record<string, 'wide' | 'narrow'>
  columnHeight?: 'compact' | 'standard' | 'tall' | 'full'
  /** The host has given the board a definite height to fill, so `columnHeight`
   *  steps aside — see `KanbanBoard`. */
  fillHeight?: boolean
  /** When supplied, the header becomes a button that selects this column. */
  onSelect?: (col: string, e: React.MouseEvent) => void
  /** This column is part of the current selection — the others dim. */
  selected?: boolean
}) {
  const { setNodeRef, isOver } = useDroppable({ id: col, data: { type: 'column' } })
  const colourClass = LANE_BORDER[idx % LANE_BORDER.length]
  const cardIds = cards.map((c) => String(c['id'] ?? ''))
  // `columnHeight` is a CAP on a content-sized column — the right thing when
  // the board sizes itself. When the host has already fixed the board's height
  // (a widget set to Short/Tall/Full) the cap is what leaves dead space under
  // the board: the card said 640px, `max-h-96` said 384px, and the difference
  // was empty. In that case the column fills instead.
  const heightCls = fillHeight
    ? 'min-h-0'
    : columnHeight === 'compact' ? 'max-h-48'
    : columnHeight === 'tall' ? 'max-h-[600px]'
    : columnHeight === 'full' ? 'max-h-[calc(100vh-12rem)]'
    : 'max-h-96'

  return (
    <div
      ref={setNodeRef}
      className={cn(
        'w-64 shrink-0 rounded-lg border border-border bg-surface flex flex-col transition-all',
        fillHeight && 'h-full min-h-0',
        colourClass,
        isOver && !isPreview && 'ring-2 ring-primary/40 border-primary/40 bg-primary/5',
      )}
    >
      {/* Header. Clicking it (when the host wants selections) cross-filters the
          page by this column's value — a kanban column is a slice. */}
      <div
        className={cn(
          'flex items-center gap-2 px-3 py-2 border-b border-border/50',
          onSelect && 'cursor-pointer hover:bg-muted/30 transition-colors',
          selected && 'bg-primary/10',
        )}
        onClick={onSelect ? (e) => onSelect(col, e) : undefined}
        title={onSelect ? 'Filter this page by this column' : undefined}
      >
        <span className={cn(
          'text-xs font-semibold truncate flex-1',
          selected ? 'text-primary' : 'text-foreground',
        )}>
          {columnLabels?.[col] ?? col}
        </span>
        <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-muted text-muted-foreground font-medium">
          {cards.length}
        </span>
      </div>

      {/* Cards */}
      <div
        className={cn(
          'flex flex-col gap-2 p-2 flex-1 overflow-y-auto',
          heightCls,
          // Only when the column is content-sized: a filling column needs
          // `min-h-0` (already in `heightCls`) so it can scroll instead, and a
          // second min-height on the same element would fight it.
          !fillHeight && 'min-h-[48px]',
          isOver && !isPreview && 'bg-primary/5',
        )}
      >
        <SortableContext items={cardIds} strategy={verticalListSortingStrategy}>
          {cards.map((card, idx) => (
            <DraggableCard
              // Prefer the record's stable id; fall back to position so the
              // key stays consistent across renders (Math.random() here would
              // remount the card every render — also CodeQL js/insecure-randomness).
              key={String(card['id'] ?? `__no_id_${idx}`)}
              card={card}
              titleField={titleField}
              secondaryFields={secondaryFields}
              columnValue={col}
              isPreview={isPreview}
              fieldMeta={fieldMeta}
              orgId={orgId}
              onEdit={onEditRecord}
              onOpenForm={onOpenForm}
              onOpenRecord={onOpenRecord}
              onOpenDetail={onOpenDetail}
              editFormId={editFormId}
              fieldsLayout={fieldsLayout}
            />
          ))}
        </SortableContext>
        {cards.length === 0 && (
          <div className={cn(
            'flex-1 rounded-md border-2 border-dashed border-border/40 min-h-[36px]',
            isOver && !isPreview && 'border-primary/40',
          )} />
        )}
      </div>

      {/* Add card */}
      {!isPreview && (onAddViaForm || onAddCard) && (
        <button
          onClick={() => onAddViaForm ? onAddViaForm(col) : onAddCard!(col)}
          className="flex items-center gap-1.5 px-3 py-2 text-[11px] text-muted-foreground/50 hover:text-muted-foreground border-t border-border/50 transition-colors"
        >
          <Plus className="h-3 w-3" />Add card
        </button>
      )}
    </div>
  )
}

// ── Kanban board (shared between builder preview and dashboard view) ───────────

export function KanbanBoard({
  config,
  records,
  onMoveCard,
  onAddCard,
  onEditRecord,
  onReorderCards,
  isPreview = false,
  columnLabels,
  fieldMeta,
  orgId,
  appId,
  onColumnSelect,
  selectedColumns,
  onOpenRecord,
  onOpenDetail,
  fillHeight = false,
}: {
  config: KanbanConfig
  records: Record<string, unknown>[]
  onMoveCard?: (recordId: string, newValue: string) => void
  onAddCard?: (columnValue: string) => void
  onEditRecord?: (id: string, changes: Record<string, unknown>) => void
  onReorderCards?: (col: string, orderedIds: string[]) => void
  isPreview?: boolean
  columnLabels?: Record<string, string>
  fieldMeta?: FieldMeta
  orgId?: string
  appId?: string
  /** When supplied, column headers become clickable and report which column was
   *  picked. The event travels too, so ctrl/cmd/shift-click can add to the
   *  selection rather than replace it. */
  onColumnSelect?: (col: string, e: React.MouseEvent) => void
  /** Columns currently selected; the rest of the board dims. */
  selectedColumns?: string[]
  /** Clicking a card opens that record's screen instead of the linked-form
   *  popup. A card is one record, so this is a record drill — separate from the
   *  column header's selection drill above. */
  onOpenRecord?: (recordId: string) => void
  /** Last rung: open the shared record panel in place. Set unconditionally by
   *  the page widget, so a card is never inert. */
  onOpenDetail?: (recordId: string) => void
  /**
   * The host has already decided how tall the board is (a page widget set to
   * Short / Tall / Full) and wants it filled.
   *
   * Without this the board is content-sized with each column capped by the
   * kanban's own `column_height` preset — a cap that has no idea what height
   * the host handed it. A "Tall" (640px) widget holding a standard board
   * (`max-h-96`, 384px) left ~220px of empty card under the columns. When this
   * is set the columns take the height instead of the cap, and their card
   * lists scroll.
   *
   * Off by default: a content-sized board must stay capped, or a long column
   * runs down the page.
   */
  fillHeight?: boolean
}) {
  const colField = config.column_field
  const titleField = config.title_field
  const secondaryFields = config.secondary_fields ?? []
  const fieldsLayout = config.fields_layout ?? {}
  const columnHeight = config.column_height ?? 'standard'

  // Optimistic pending moves: recordId → new column value
  const [pendingMoves, setPendingMoves] = useState<Record<string, string>>({})
  // Card ordering within columns — seeded from saved config, updated on drag
  const [localCardOrders, setLocalCardOrders] = useState<Record<string, string[]>>(config.card_order ?? {})
  useEffect(() => { setLocalCardOrders(config.card_order ?? {}) }, [config.card_order])
  // Only clear pending moves when records refresh (cross-column move completed)
  useEffect(() => { setPendingMoves({}) }, [records])

  // Card edit / form popup state
  const [editingRecord, setEditingRecord] = useState<Record<string, unknown> | null>(null)
  const [formPopup, setFormPopup] = useState<{ formId: string; recordId: string | null; prefill?: Record<string, string> } | null>(null)
  const qc = useQueryClient()

  // Track the active drag
  const [activeDragData, setActiveDragData] = useState<{
    id: string; title: string; secondaryData: { key: string; value: string }[]
  } | null>(null)

  const cardSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 8 } }),
  )

  // Build ordered column list
  const discoveredValues = useMemo(() => {
    const seen = new Set<string>()
    for (const r of records) {
      const v = r[colField]
      if (v != null && v !== '') seen.add(String(v))
    }
    return [...seen]
  }, [records, colField])

  const orderedCols = useMemo(() => {
    const ordered = config.column_order.length > 0 ? config.column_order : discoveredValues
    const extra = discoveredValues.filter((v) => !ordered.includes(v))
    return [...ordered, ...extra]
  }, [config.column_order, discoveredValues])

  const allCols = orderedCols.length > 0 ? orderedCols : ['(No values)']

  // Apply pending moves before grouping for optimistic UI
  const effectiveRecords = useMemo(() => {
    if (Object.keys(pendingMoves).length === 0) return records
    return records.map((r) => {
      const pending = pendingMoves[String(r['id'])]
      return pending ? { ...r, [colField]: pending } : r
    })
  }, [records, pendingMoves, colField])

  // Group records by column value, then apply local ordering within each column
  const grouped = useMemo(() => {
    const map: Record<string, Record<string, unknown>[]> = {}
    for (const col of allCols) map[col] = []
    for (const r of effectiveRecords) {
      const v = r[colField] != null && r[colField] !== '' ? String(r[colField]) : null
      if (v && map[v] !== undefined) map[v].push(r)
    }
    // Apply local reorder within each column
    for (const col of allCols) {
      const order = localCardOrders[col]
      if (order) {
        map[col] = [...map[col]].sort((a, b) => {
          const ai = order.indexOf(String(a['id']))
          const bi = order.indexOf(String(b['id']))
          return (ai === -1 ? 9999 : ai) - (bi === -1 ? 9999 : bi)
        })
      }
    }
    return map
  }, [effectiveRecords, colField, allCols, localCardOrders])

  if (!colField || !titleField) {
    return (
      <div className="flex items-center justify-center h-40 text-sm text-muted-foreground">
        Configure Column field and Title field to preview the board
      </div>
    )
  }

  const handleDragStart = (event: DragStartEvent) => {
    const data = event.active.data.current as { columnValue: string; record: Record<string, unknown> } | undefined
    if (!data) return
    const title = data.record[titleField] != null ? String(data.record[titleField]) : '(untitled)'
    const secondaryData = secondaryFields
      .filter((sf) => data.record[sf] != null && data.record[sf] !== '')
      .map((sf) => ({ key: sf, value: String(data.record[sf]) }))
    setActiveDragData({ id: String(event.active.id), title, secondaryData })
  }

  const handleDragEnd = (event: DragEndEvent) => {
    setActiveDragData(null)
    const { active, over } = event
    if (!over || active.id === over.id) return

    const cardId = String(active.id)
    const activeData = active.data.current as { type?: string; columnValue: string } | undefined
    const overData = over.data.current as { type?: string; columnValue?: string } | undefined
    const sourceCol = activeData?.columnValue
    if (!sourceCol) return

    // Determine target column: over a card → use that card's column; over a column → use column id
    const isOverCard = overData?.type === 'card'
    const targetCol = isOverCard ? (overData?.columnValue ?? sourceCol) : String(over.id)

    if (sourceCol === targetCol) {
      // Same-column reorder
      const currentOrder = localCardOrders[sourceCol] ?? (grouped[sourceCol] ?? []).map((r) => String(r['id']))
      const overId = String(over.id)
      const oldIdx = currentOrder.indexOf(cardId)
      const newIdx = currentOrder.indexOf(overId)
      if (oldIdx === -1 || newIdx === -1 || oldIdx === newIdx) return
      const newOrder = arrayMove(currentOrder, oldIdx, newIdx)
      setLocalCardOrders((prev) => ({ ...prev, [sourceCol]: newOrder }))
      onReorderCards?.(sourceCol, newOrder)
    } else {
      // Cross-column move
      if (!onMoveCard) return
      setPendingMoves((prev) => ({ ...prev, [cardId]: targetCol }))
      onMoveCard(cardId, targetCol)
    }
  }

  return (
    <>
      <DndContext
        sensors={isPreview ? [] : cardSensors}
        collisionDetection={closestCenter}
        onDragStart={handleDragStart}
        onDragEnd={handleDragEnd}
      >
        {/* `flex-1`, not `h-full`: the host stacks a search bar above this, so
            the board takes what is left of the card rather than all of it. */}
        <div className={cn('flex gap-3 overflow-x-auto pb-2', fillHeight && 'flex-1 min-h-0')}>
          {allCols.map((col, idx) => (
            <DroppableColumn
              key={col}
              col={col}
              idx={idx}
              cards={grouped[col] ?? []}
              colField={colField}
              titleField={titleField}
              secondaryFields={secondaryFields}
              isPreview={isPreview}
              onAddCard={config.add_form_id ? undefined : onAddCard}
              onAddViaForm={(orgId && appId && config.add_form_id)
                ? (col) => setFormPopup({ formId: config.add_form_id!, recordId: null, prefill: { [colField]: col } })
                : undefined}
              columnLabels={columnLabels}
              fieldMeta={fieldMeta}
              orgId={orgId}
              onEditRecord={onEditRecord ? setEditingRecord : undefined}
              onOpenForm={(orgId && appId) ? (formId, recordId) => setFormPopup({ formId, recordId }) : undefined}
              onOpenRecord={onOpenRecord}
              onOpenDetail={onOpenDetail}
              editFormId={config.add_form_id}
              fieldsLayout={fieldsLayout}
              columnHeight={columnHeight}
              fillHeight={fillHeight}
              onSelect={onColumnSelect}
              selected={selectedColumns?.includes(col)}
            />
          ))}
        </div>

        <DragOverlay dropAnimation={{ duration: 150, easing: 'ease' }}>
          {activeDragData && (
            <CardGhost title={activeDragData.title} secondaryData={activeDragData.secondaryData} />
          )}
        </DragOverlay>
      </DndContext>

      {editingRecord && orgId && onEditRecord && (
        <CardEditModal
          record={editingRecord}
          titleField={titleField}
          columnField={colField}
          secondaryFields={secondaryFields}
          fieldMeta={fieldMeta}
          orgId={orgId}
          onSave={(changes) => onEditRecord(String(editingRecord['id']), changes)}
          onClose={() => setEditingRecord(null)}
        />
      )}

      {formPopup && orgId && appId && config.table_id && (
        <FormPopupModal
          formId={formPopup.formId}
          tableId={config.table_id}
          recordId={formPopup.recordId}
          orgId={orgId}
          appId={appId}
          prefillByFieldName={formPopup.prefill}
          onClose={() => setFormPopup(null)}
          onSuccess={() => {
            qc.invalidateQueries({ queryKey: ['table-records', config.table_id] })
            qc.invalidateQueries({ queryKey: ['all-records', config.table_id] })
            setFormPopup(null)
          }}
        />
      )}
    </>
  )
}

// ── Kanban search / filter bar ────────────────────────────────────────────────

export function KanbanSearchBar({
  fields,
  totalCount,
  filteredCount,
  onSearchChange,
  onFilterChange,
}: {
  fields: { name: string; field_type: string }[]
  totalCount: number
  filteredCount: number
  onSearchChange: (s: string) => void
  onFilterChange: (f: Record<string, string>) => void
}) {
  const [search, setSearch] = useState('')
  const [filters, setFilters] = useState<Record<string, string>>({})
  const [selectedField, setSelectedField] = useState('')
  const [filterValue, setFilterValue] = useState('')
  const debounceRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)

  const handleSearch = (val: string) => {
    setSearch(val)
    clearTimeout(debounceRef.current)
    debounceRef.current = setTimeout(() => onSearchChange(val), 300)
  }

  const addFilter = () => {
    if (!selectedField || !filterValue.trim()) return
    const next = { ...filters, [selectedField]: filterValue.trim() }
    setFilters(next)
    onFilterChange(next)
    setSelectedField('')
    setFilterValue('')
  }

  const removeFilter = (field: string) => {
    const next = { ...filters }
    delete next[field]
    setFilters(next)
    onFilterChange(next)
  }

  const clearAll = () => {
    setSearch('')
    setFilters({})
    onSearchChange('')
    onFilterChange({})
  }

  const isFiltered = search.length > 0 || Object.keys(filters).length > 0

  return (
    <div className="flex flex-col gap-1.5 mb-3">
      <div className="flex items-center gap-2 flex-wrap">
        {/* Search input */}
        <div className="relative flex-1 min-w-[160px]">
          <Search className="absolute left-2 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
          <input
            value={search}
            onChange={(e) => handleSearch(e.target.value)}
            placeholder="Search cards…"
            className="w-full pl-7 pr-2 h-7 text-xs rounded-md border border-input bg-background text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
          />
        </div>
        {/* Field picker */}
        <select
          value={selectedField}
          onChange={(e) => setSelectedField(e.target.value)}
          className="h-7 text-xs rounded-md border border-input bg-background text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
        >
          <option value="">Field…</option>
          {fields.map((f) => (
            <option key={f.name} value={f.name}>{f.name.replace(/_/g, ' ')}</option>
          ))}
        </select>
        {/* Value input */}
        <input
          value={filterValue}
          onChange={(e) => setFilterValue(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && addFilter()}
          placeholder="Value…"
          disabled={!selectedField}
          className="h-7 w-28 text-xs rounded-md border border-input bg-background text-foreground px-2 placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring disabled:opacity-40"
        />
        <button
          onClick={addFilter}
          disabled={!selectedField || !filterValue.trim()}
          className="h-7 px-2 text-xs rounded-md border border-border text-muted-foreground hover:text-foreground hover:border-primary/50 disabled:opacity-30 transition-colors"
        >
          Add
        </button>
        {isFiltered && (
          <button
            onClick={clearAll}
            className="h-7 px-2 text-xs rounded-md border border-border text-muted-foreground hover:text-destructive hover:border-destructive/50 transition-colors flex items-center gap-1"
          >
            <X className="h-3 w-3" /> Clear
          </button>
        )}
        {isFiltered && (
          <span className="text-xs text-muted-foreground whitespace-nowrap">
            {filteredCount} of {totalCount}
          </span>
        )}
      </div>
      {/* Active filter chips */}
      {Object.keys(filters).length > 0 && (
        <div className="flex items-center gap-1 flex-wrap">
          {Object.entries(filters).map(([field, val]) => (
            <span
              key={field}
              className="flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full bg-primary/10 text-primary border border-primary/20"
            >
              <span className="font-medium">{field.replace(/_/g, ' ')}</span>: {val}
              <button onClick={() => removeFilter(field)} className="ml-0.5 hover:text-destructive transition-colors">
                <X className="h-2.5 w-2.5" />
              </button>
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

// ── Sortable column value row (left panel) ─────────────────────────────────────

function SortableColValue({ value, label, onDelete }: { value: string; label?: string; onDelete: () => void }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id: value })
  return (
    <div
      ref={setNodeRef}
      style={{ transform: CSS.Transform.toString(transform), transition, opacity: isDragging ? 0.4 : 1 }}
      className="flex items-center gap-2 rounded-md border border-border bg-surface px-2 py-1.5"
    >
      <button {...attributes} {...listeners} className="cursor-grab active:cursor-grabbing text-muted-foreground/30 touch-none">
        <GripVertical className="h-3.5 w-3.5" />
      </button>
      <span className="text-xs text-foreground flex-1 truncate">{label ?? value}</span>
      <button onClick={onDelete} className="text-muted-foreground/30 hover:text-destructive transition-colors">
        <X className="h-3 w-3" />
      </button>
    </div>
  )
}

// ── Page ──────────────────────────────────────────────────────────────────────

export function KanbanBuilderPage() {
  const { orgId, appId, kanbanId } = useParams<{ orgId: string; appId: string; kanbanId: string }>()
  const navigate = useNavigate()
  const qc = useQueryClient()

  const colOrderSensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  )

  // Remote data
  const { data: kanban } = useQuery({
    queryKey: ['report', kanbanId],
    queryFn: () => reportsApi.get(orgId!, appId!, kanbanId!),
    enabled: !!kanbanId,
  })

  const remoteConfig = kanban?.config as KanbanConfig | undefined

  const { data: tableInfo } = useQuery({
    queryKey: ['table', remoteConfig?.table_id],
    queryFn: () => tablesApi.get(orgId!, remoteConfig!.table_id),
    enabled: !!remoteConfig?.table_id,
  })

  const scopeChain = useScopeChain(tableInfo, orgId!)

  const { data: allRecordsResult } = useQuery({
    queryKey: ['all-records', remoteConfig?.table_id, scopeChain],
    queryFn: () => tablesApi.listRecords(orgId!, remoteConfig!.table_id, {
      page_size: 500,
      scope_chain: scopeChain ?? undefined,
    }),
    enabled: !!remoteConfig?.table_id,
    staleTime: 30_000,
  })
  const allRecords = allRecordsResult?.items ?? []

  // Local config state
  const [cfg, setCfg] = useState<KanbanConfig>({
    table_id: '', column_field: '', title_field: '', column_order: [], secondary_fields: [],
  })
  const [initialized, setInitialized] = useState(false)
  const [newColValue, setNewColValue] = useState('')
  const [saveStatus, setSaveStatus] = useState<'idle' | 'saved' | 'error'>('idle')
  const [search, setSearch] = useState('')
  const [fieldFilters, setFieldFilters] = useState<Record<string, string>>({})

  useEffect(() => {
    if (remoteConfig && !initialized) {
      setCfg({
        table_id: remoteConfig.table_id ?? '',
        column_field: remoteConfig.column_field ?? '',
        title_field: remoteConfig.title_field ?? '',
        column_order: remoteConfig.column_order ?? [],
        secondary_fields: remoteConfig.secondary_fields ?? [],
        fields_layout: remoteConfig.fields_layout ?? {},
        column_height: remoteConfig.column_height ?? 'standard',
      })
      setInitialized(true)
    }
  }, [remoteConfig, initialized])

  const saveMutation = useMutation({
    mutationFn: () => reportsApi.update(orgId!, appId!, kanbanId!, { config: cfg, table_id: cfg.table_id }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['report', kanbanId] })
      qc.invalidateQueries({ queryKey: ['reports', orgId, appId] })
      setSaveStatus('saved')
      setTimeout(() => setSaveStatus('idle'), 2000)
    },
    onError: () => setSaveStatus('error'),
  })

  const SYSTEM_FIELDS = new Set(['id', 'created_at', 'updated_at', 'created_by', 'updated_by'])
  const fields = (tableInfo?.fields ?? []).filter((f) => !f.is_primary_key && !SYSTEM_FIELDS.has(f.name))
  const fieldOptions = fields.map((f) => f.name)

  const fieldMeta: FieldMeta = useMemo(() =>
    Object.fromEntries(fields.map((f) => [f.name, { field_type: f.field_type, related_table_id: f.related_table_id, linked_form_id: f.linked_form_id }])),
    [fields],
  )

  const { data: appForms = [] } = useQuery({
    queryKey: ['forms', orgId, appId],
    queryFn: () => formsApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })
  // Only show forms linked to the same table as the kanban
  const tableLinkedForms = useMemo(
    () => appForms.filter((f) => f.table_id === cfg.table_id),
    [appForms, cfg.table_id],
  )

  const filterableFields = useMemo(
    () => fields.filter((f) => f.name !== cfg.column_field),
    [fields, cfg.column_field],
  )

  const filteredRecords = useMemo(() => {
    if (!search && Object.keys(fieldFilters).length === 0) return allRecords as Record<string, unknown>[]
    const lower = search.toLowerCase()
    return (allRecords as Record<string, unknown>[]).filter((record) => {
      if (search) {
        const hay = [cfg.title_field, ...(cfg.secondary_fields ?? [])]
          .map((f) => String(record[f] ?? '')).join(' ').toLowerCase()
        if (!hay.includes(lower)) return false
      }
      for (const [f, v] of Object.entries(fieldFilters)) {
        if (!String(record[f] ?? '').toLowerCase().includes(v.toLowerCase())) return false
      }
      return true
    })
  }, [allRecords, search, fieldFilters, cfg.title_field, cfg.secondary_fields])

  // Resolve FK column labels if column_field is a relation field
  const colFieldMeta = fields.find((f) => f.name === cfg.column_field)
  const colRelatedTableId = colFieldMeta?.field_type === 'relation' ? colFieldMeta.related_table_id : null
  const colLookupId = colFieldMeta?.field_type === 'lookup' ? (colFieldMeta.formula ?? null) : null

  const { data: colRelatedInfo } = useQuery({
    queryKey: ['table', colRelatedTableId],
    queryFn: () => tablesApi.get(orgId!, colRelatedTableId!),
    enabled: !!colRelatedTableId,
    staleTime: 300_000,
  })

  // Load all related records — used only for label resolution
  const { data: colRelatedRecords } = useQuery({
    queryKey: ['all-records', colRelatedTableId],
    queryFn: () => tablesApi.listRecords(orgId!, colRelatedTableId!, { page_size: 500 }),
    enabled: !!colRelatedTableId,
    staleTime: 60_000,
  })

  // For lookup column fields: fetch options to use as column labels and auto-populate order
  const { data: colLookupOptions = [] } = useQuery({
    queryKey: ['lookup-options', colLookupId],
    queryFn: () => lookupsApi.resolve(colLookupId!),
    enabled: !!colLookupId,
    staleTime: 300_000,
  })

  // IDs that actually appear in the (already scope-filtered) allRecords — these are the
  // only columns that should be visible under the current global filter.
  const scopedRelColIds = useMemo(() => {
    if (!colRelatedTableId || !cfg.column_field) return null
    return [...new Set(
      allRecords
        .map((r) => r[cfg.column_field])
        .filter((v) => v != null && v !== '')
        .map((v) => String(v)),
    )]
  }, [colRelatedTableId, allRecords, cfg.column_field])

  // Sync column_order from actual record values (non-relation, non-lookup fields)
  useEffect(() => {
    if (!cfg.column_field || !initialized || !!colRelatedTableId || !!colLookupId) return
    const discovered = [...new Set(
      (allRecords as Record<string, unknown>[])
        .map((r) => { const v = r[cfg.column_field]; return v != null && v !== '' ? String(v) : null })
        .filter(Boolean) as string[]
    )]
    if (discovered.length === 0) return
    setCfg((prev) => {
      const newVals = discovered.filter((v) => !prev.column_order.includes(v))
      if (newVals.length === 0) return prev
      return { ...prev, column_order: [...prev.column_order, ...newVals] }
    })
  }, [cfg.column_field, allRecords, initialized, colRelatedTableId]) // eslint-disable-line react-hooks/exhaustive-deps

  // For relation column fields: sync column_order to only IDs present in scoped records.
  // Preserves user's relative ordering, removes out-of-scope IDs, appends new ones.
  useEffect(() => {
    if (!initialized || !colRelatedTableId || !scopedRelColIds) return
    setCfg((prev) => {
      const preserved = prev.column_order.filter((v) => scopedRelColIds.includes(v))
      const added = scopedRelColIds.filter((v) => !preserved.includes(v))
      const next = [...preserved, ...added]
      if (next.length === prev.column_order.length && next.every((v, i) => v === prev.column_order[i])) return prev
      return { ...prev, column_order: next }
    })
  }, [initialized, colRelatedTableId, scopedRelColIds]) // eslint-disable-line react-hooks/exhaustive-deps

  // For lookup column fields: auto-populate column_order from lookup options
  useEffect(() => {
    if (!initialized || !colLookupId || colLookupOptions.length === 0) return
    setCfg((prev) => {
      const optValues = colLookupOptions.map((o: { value: string }) => o.value)
      const newVals = optValues.filter((v) => !prev.column_order.includes(v))
      if (newVals.length === 0) return prev
      return { ...prev, column_order: [...prev.column_order, ...newVals] }
    })
  }, [initialized, colLookupId, colLookupOptions]) // eslint-disable-line react-hooks/exhaustive-deps

  const columnLabels = useMemo(() => {
    if (colLookupOptions.length > 0) {
      return Object.fromEntries(colLookupOptions.map((o: { value: string; label: string }) => [o.value, o.label]))
    }
    if (!colRelatedTableId || !colRelatedInfo || !colRelatedRecords) return undefined
    const lf = colRelatedInfo.fields.find((f) => !f.is_system && !f.is_primary_key && f.field_type !== 'formula')?.name
    const map: Record<string, string> = {}
    for (const r of colRelatedRecords.items) {
      const id = String(r['id'])
      map[id] = lf && r[lf] != null && r[lf] !== '' ? String(r[lf]) : id.slice(0, 8)
    }
    return map
  }, [colLookupOptions, colRelatedTableId, colRelatedRecords, colRelatedInfo])

  const toggleSecondary = (name: string) => {
    setCfg((prev) => {
      const has = prev.secondary_fields.includes(name)
      const next = has
        ? prev.secondary_fields.filter((f) => f !== name)
        : [...prev.secondary_fields, name]
      return { ...prev, secondary_fields: next }
    })
  }

  const addColValue = () => {
    const v = newColValue.trim()
    if (!v || cfg.column_order.includes(v)) return
    setCfg((prev) => ({ ...prev, column_order: [...prev.column_order, v] }))
    setNewColValue('')
  }

  const removeColValue = (v: string) =>
    setCfg((prev) => ({ ...prev, column_order: prev.column_order.filter((c) => c !== v) }))

  const handleColDragEnd = (event: DragEndEvent) => {
    const { active, over } = event
    if (!over || active.id === over.id) return
    const oldIdx = cfg.column_order.indexOf(String(active.id))
    const newIdx = cfg.column_order.indexOf(String(over.id))
    if (oldIdx === -1 || newIdx === -1) return
    setCfg((prev) => ({ ...prev, column_order: arrayMove(prev.column_order, oldIdx, newIdx) }))
  }

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="flex items-center gap-3 mb-5 shrink-0">
        <button
          onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/kanbans`)}
          className="p-1.5 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <ArrowLeft className="h-4 w-4" />
        </button>
        <div className="flex items-center gap-2 flex-1">
          <KanbanSquare className="h-5 w-5 text-warning" />
          <h1 className="text-xl font-semibold text-foreground">{kanban?.name ?? 'Kanban Builder'}</h1>
        </div>
        <Button
          size="sm"
          onClick={() => saveMutation.mutate()}
          isLoading={saveMutation.isPending}
          variant={saveStatus === 'error' ? 'destructive' : saveStatus === 'saved' ? 'outline' : 'default'}
        >
          <Save className="h-3.5 w-3.5" />
          {saveStatus === 'saved' ? 'Saved!' : saveStatus === 'error' ? 'Failed' : 'Save'}
        </Button>
      </div>

      <div className="flex gap-5 flex-1 min-h-0 overflow-hidden">
        {/* ── Left: config panel ──────────────────────────────────────────── */}
        <div className="w-72 shrink-0 flex flex-col gap-5 overflow-y-auto">

          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">Field Mapping</p>
            <div className="space-y-3">
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Column field <span className="text-muted-foreground">(groups cards into lanes)</span>
                </label>
                <select
                  value={cfg.column_field}
                  onChange={(e) => setCfg((prev) => ({ ...prev, column_field: e.target.value, column_order: [] }))}
                  className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                >
                  <option value="">— select a field —</option>
                  {fieldOptions.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </div>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-foreground">
                  Title field <span className="text-muted-foreground">(card headline)</span>
                </label>
                <select
                  value={cfg.title_field}
                  onChange={(e) => setCfg((prev) => ({ ...prev, title_field: e.target.value }))}
                  className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
                >
                  <option value="">— select a field —</option>
                  {fieldOptions.map((f) => <option key={f} value={f}>{f}</option>)}
                </select>
              </div>
            </div>
          </section>

          {fields.length > 0 && (
            <section>
              <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-1">
                Secondary fields
              </p>
              <div className="space-y-1">
                {fields
                  .filter((f) => f.name !== cfg.column_field && f.name !== cfg.title_field)
                  .map((f) => {
                    const checked = cfg.secondary_fields.includes(f.name)
                    const layout = cfg.fields_layout?.[f.name] ?? 'wide'
                    return (
                      <div
                        key={f.name}
                        className={cn(
                          'flex items-center gap-2 px-2 py-1.5 rounded-md',
                          checked ? 'bg-primary/10' : 'hover:bg-muted/50',
                        )}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleSecondary(f.name)}
                          className="h-3.5 w-3.5 rounded accent-primary cursor-pointer"
                        />
                        <span className="text-xs text-foreground flex-1 truncate cursor-pointer" onClick={() => toggleSecondary(f.name)}>{f.name}</span>
                        <span className="text-[10px] text-muted-foreground">{f.field_type}</span>
                        {checked && (
                          <div className="flex rounded border border-border overflow-hidden text-[10px] shrink-0">
                            {(['wide', 'narrow'] as const).map((v) => (
                              <button
                                key={v}
                                onClick={(e) => { e.preventDefault(); setCfg((p) => ({ ...p, fields_layout: { ...(p.fields_layout ?? {}), [f.name]: v } })) }}
                                className={cn(
                                  'px-1.5 py-0.5 transition-colors',
                                  layout === v ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted/50',
                                )}
                              >
                                {v === 'wide' ? 'W' : 'N'}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    )
                  })}
              </div>
            </section>
          )}

          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">Column order</p>
            <DndContext sensors={colOrderSensors} collisionDetection={closestCenter} onDragEnd={handleColDragEnd}>
              <SortableContext items={cfg.column_order} strategy={verticalListSortingStrategy}>
                <div className="space-y-1.5 mb-2">
                  {cfg.column_order.map((v) => (
                    <SortableColValue key={v} value={v} label={columnLabels?.[v]} onDelete={() => removeColValue(v)} />
                  ))}
                </div>
              </SortableContext>
            </DndContext>
            {cfg.column_order.length === 0 && (
              <p className="text-[11px] text-muted-foreground mb-2 px-1">
                Auto-detected from data, or add custom values below.
              </p>
            )}
            <div className="flex gap-1.5">
              <input
                value={newColValue}
                onChange={(e) => setNewColValue(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && (e.preventDefault(), addColValue())}
                placeholder="Add column value…"
                className="flex-1 h-7 px-2 text-xs rounded-md border border-input bg-input text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-1 focus:ring-ring"
              />
              <button
                onClick={addColValue}
                disabled={!newColValue.trim()}
                className="h-7 w-7 flex items-center justify-center rounded-md border border-border text-muted-foreground hover:text-foreground hover:border-primary/50 disabled:opacity-30 transition-colors"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
          </section>

          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">Display</p>
            <div className="space-y-1.5">
              <label className="text-xs font-medium text-foreground">Column height</label>
              <select
                value={cfg.column_height ?? 'standard'}
                onChange={(e) => setCfg((p) => ({ ...p, column_height: e.target.value as KanbanConfig['column_height'] }))}
                className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
              >
                <option value="compact">Compact (~4 cards)</option>
                <option value="standard">Standard (~6 cards)</option>
                <option value="tall">Tall (~12 cards)</option>
                <option value="full">Full viewport height</option>
              </select>
            </div>
          </section>

          <section>
            <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-2">Add Card Form</p>
            <div className="space-y-1.5">
              <label className="text-xs text-muted-foreground">
                Form to open when clicking "+ Add card". The column field is pre-filled automatically.
              </label>
              <select
                value={cfg.add_form_id ?? ''}
                onChange={(e) => setCfg((p) => ({ ...p, add_form_id: e.target.value || undefined }))}
                className="w-full h-8 text-xs rounded-md border border-input bg-input text-foreground px-2 focus:outline-none focus:ring-1 focus:ring-ring"
              >
                <option value="">— create blank card (no form) —</option>
                {tableLinkedForms.map((f) => (
                  <option key={f.id} value={f.id}>{f.name}</option>
                ))}
              </select>
              {cfg.table_id && tableLinkedForms.length === 0 && (
                <p className="text-[11px] text-muted-foreground/60">
                  No forms linked to this table yet. Create one in Forms.
                </p>
              )}
            </div>
          </section>

          <GlobalFilterPanel orgId={orgId!} />
        </div>

        {/* ── Right: live preview ──────────────────────────────────────────── */}
        <div className="flex-1 min-w-0 overflow-auto">
          <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground mb-3">
            Live Preview
            <span className="ml-2 normal-case font-normal text-muted-foreground/60">
              ({(allRecords as unknown[]).length} records · drag disabled in preview)
            </span>
          </p>
          <KanbanSearchBar
            fields={filterableFields}
            totalCount={(allRecords as unknown[]).length}
            filteredCount={filteredRecords.length}
            onSearchChange={setSearch}
            onFilterChange={setFieldFilters}
          />
          <KanbanBoard
            config={cfg}
            records={filteredRecords}
            isPreview
            columnLabels={columnLabels}
            fieldMeta={fieldMeta}
            orgId={orgId!}
            appId={appId!}
            onReorderCards={(col, orderedIds) => setCfg((p) => ({ ...p, card_order: { ...(p.card_order ?? {}), [col]: orderedIds } }))}
          />
        </div>
      </div>
    </div>
  )
}
