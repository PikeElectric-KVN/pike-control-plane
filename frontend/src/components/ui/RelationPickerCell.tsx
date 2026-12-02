import { useState, useRef } from 'react'
import { createPortal } from 'react-dom'
import { useQuery } from '@tanstack/react-query'
import { tablesApi } from '@/api/tables'
import { loadRecordLabel } from '@/utils/recordLabels'
import { Link2, X } from 'lucide-react'
import { cn } from '@/utils/cn'
import { useScopeChain } from '@/components/ui/GlobalFilterPanel'
import type { Field } from '@/types'

/** The parent column to show as the relation's display value. Honors an
 *  explicit `displayField` (the per-grid/form "Display column" choice) when it
 *  names a real field; otherwise falls back to the first non-system, non-PK,
 *  non-formula field. */
function labelField(fields: Field[], displayField?: string | null): string | null {
  if (displayField && fields.some((f) => f.name === displayField)) return displayField
  const f = fields.find((f) => !f.is_system && !f.is_primary_key && f.field_type !== 'formula')
  return f?.name ?? null
}

/** Get a display label from a record given its fields + optional display col */
function recordLabel(record: Record<string, unknown>, fields: Field[], displayField?: string | null): string {
  const lf = labelField(fields, displayField)
  if (lf && record[lf] != null && record[lf] !== '') return String(record[lf])
  return String(record['id'] ?? '').slice(0, 8)
}

/** A "Display column" picker for the DataGrid / Form builders: lists the
 *  parent table's non-system fields so the author can choose which column a
 *  relation cell shows. Empty value = the auto default. */
export function RelationDisplayFieldSelect({
  orgId, relatedTableId, value, onChange, className,
}: {
  orgId: string
  relatedTableId: string
  value: string | null | undefined
  onChange: (v: string | undefined) => void
  className?: string
}) {
  const { data: tableInfo } = useQuery({
    queryKey: ['table', relatedTableId],
    queryFn: () => tablesApi.get(orgId, relatedTableId),
    staleTime: 300_000,
    enabled: !!relatedTableId,
  })
  const fields = (tableInfo?.fields ?? []).filter(
    (f) => !f.is_system && !f.is_primary_key && f.field_type !== 'formula',
  )
  return (
    <select
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value || undefined)}
      className={className}
    >
      <option value="">— auto (first column) —</option>
      {fields.map((f) => (
        <option key={f.id} value={f.name}>{f.label || f.name}</option>
      ))}
    </select>
  )
}

interface RelationPickerCellProps {
  orgId: string
  relatedTableId: string
  value: string        // stored record ID
  onCommit: (recordId: string) => void
  autoFocus?: boolean
  className?: string
  /** Parent column to show/search on (the per-grid/form "Display column").
   *  Falls back to the first non-system field when unset. */
  displayField?: string | null
  /** Fired alongside onCommit with the full picked record (all columns keyed
   *  by column name), so callers can pull mapped columns from the linked table
   *  into other fields — the relation "join". Not fired on clear/escape. */
  onPickRecord?: (record: Record<string, unknown>) => void
}

export function RelationPickerCell({ orgId, relatedTableId, value, onCommit, autoFocus = false, className, displayField, onPickRecord }: RelationPickerCellProps) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const containerRef = useRef<HTMLDivElement>(null)

  const { data: tableInfo } = useQuery({
    queryKey: ['table', relatedTableId],
    queryFn: () => tablesApi.get(orgId, relatedTableId),
    staleTime: 300_000,
    enabled: !!relatedTableId,
  })

  const fields = tableInfo?.fields ?? []
  const lf = labelField(fields, displayField)  // chosen display column, else first field

  const scopeChain = useScopeChain(tableInfo, orgId)

  const { data: results } = useQuery({
    queryKey: ['relation-search', relatedTableId, lf, query, scopeChain],
    queryFn: () => tablesApi.listRecords(orgId, relatedTableId, {
      // Use direct column filter so we don't rely on global text-field detection
      ...(query && lf ? { filter_col: lf, filter_val: query } : {}),
      page_size: 20,
      scope_chain: scopeChain ?? undefined,
    }),
    enabled: open && !!relatedTableId,
    staleTime: 10_000,
  })

  const records = results?.items ?? []
  const rect = open && containerRef.current ? containerRef.current.getBoundingClientRect() : null

  const select = (id: string) => {
    setOpen(false)
    setQuery('')
    onCommit(id)
    if (onPickRecord) {
      const rec = records.find((r) => String(r['id']) === id)
      if (rec) onPickRecord(rec as Record<string, unknown>)
    }
  }

  const clear = (e: React.MouseEvent) => {
    e.stopPropagation()
    onCommit('')
  }

  return (
    <div ref={containerRef} className={cn('relative w-full', className)}>
      <div className="flex items-center w-full focus-within:bg-primary/10 focus-within:ring-1 focus-within:ring-inset focus-within:ring-primary">
        <input
          autoFocus={autoFocus}
          value={query}
          onChange={(e) => { setQuery(e.target.value); setOpen(true) }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') { setOpen(false); onCommit(value) }
            if (e.key === 'Enter' && records.length > 0) select(String(records[0]['id']))
          }}
          placeholder="Search records…"
          className="flex-1 min-w-0 h-full px-3 py-1.5 text-xs bg-transparent border-0 outline-none text-foreground placeholder:text-muted-foreground/50"
        />
        {value && (
          <button type="button" onMouseDown={clear} className="p-1.5 text-muted-foreground/50 hover:text-foreground shrink-0">
            <X className="h-3 w-3" />
          </button>
        )}
      </div>
      {open && rect && createPortal(
        <>
          <div className="fixed inset-0 z-[9998]" onClick={() => setOpen(false)} />
          <div
            className="fixed z-[9999] w-64 rounded-md border border-border bg-surface shadow-lg overflow-hidden"
            style={{ top: rect.bottom + 2, left: rect.left }}
          >
            {records.length > 0 ? records.map((r) => (
              <button
                key={String(r['id'])}
                type="button"
                onClick={() => select(String(r['id']))}
                className="w-full flex items-center gap-2 px-3 py-2 text-xs hover:bg-muted/40 text-left"
              >
                <div className="h-5 w-5 rounded bg-primary/10 flex items-center justify-center shrink-0">
                  <Link2 className="h-3 w-3 text-primary/70" />
                </div>
                <span className="truncate text-foreground">{recordLabel(r as Record<string, unknown>, fields, displayField)}</span>
              </button>
            )) : (
              <div className="px-3 py-2 text-xs text-muted-foreground/60 italic">No records found</div>
            )}
          </div>
        </>,
        document.body
      )}
    </div>
  )
}

/** Read-only display — resolves a stored record id to its name.
 *  Labels come from `GET /tables/{id}/records/labels`, batched across every
 *  cell on screen (utils/recordLabels), so a link to any record — not just
 *  the first 500 — shows its name. `onOpen` makes the label a link (e.g. to
 *  the record's page). */
export function RelationDisplay({ relatedTableId, recordId, displayField, onOpen }: {
  /** Kept for callers; labels no longer need it. */
  orgId?: string
  relatedTableId: string
  recordId: string
  displayField?: string | null
  onOpen?: () => void
}) {
  const { data: label, isFetched } = useQuery({
    queryKey: ['record-label', relatedTableId, recordId, displayField ?? null],
    queryFn: () => loadRecordLabel(relatedTableId, recordId, displayField),
    staleTime: 120_000,
    enabled: !!relatedTableId && !!recordId,
  })

  if (!recordId) return <span className="text-muted-foreground/40 italic text-xs">empty</span>

  const text = label ?? (isFetched ? recordId.slice(0, 8) : null)
  return (
    <span className="flex items-center gap-1.5 text-xs min-w-0">
      <div className="h-4 w-4 rounded bg-primary/10 flex items-center justify-center shrink-0">
        <Link2 className="h-2.5 w-2.5 text-primary/70" />
      </div>
      {text == null ? (
        <span className="text-muted-foreground/40 italic">…</span>
      ) : onOpen ? (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onOpen() }}
          className="truncate text-primary hover:underline text-left"
          title={label ? undefined : 'Not visible to you, or no longer exists'}
        >
          {text}
        </button>
      ) : (
        <span className="truncate" title={label ? undefined : 'Not visible to you, or no longer exists'}>{text}</span>
      )}
    </span>
  )
}
