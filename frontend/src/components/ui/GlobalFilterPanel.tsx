/**
 * GlobalFilterPanel — app-level hierarchical context filter.
 * Rendered in the published portal sidebar and dashboard views.
 *
 * Also exports `useScopeChain` — a hook that widgets use to inject
 * the global filter as an N-hop subquery into their listRecords calls.
 */
import { useState, useRef, useMemo } from 'react'
import { createPortal } from 'react-dom'
import { useQuery, useQueries } from '@tanstack/react-query'
import { X, Filter, ChevronDown } from 'lucide-react'
import { tablesApi } from '@/api/tables'
import { useAppStore } from '@/store/appStore'
import { cn } from '@/utils/cn'
import { Skeleton } from '@/components/ui/skeleton'
import type { FilterChainEntry } from '@/types'
import type { Field, Table } from '@/types'

// ── Scope chain types ────────────────────────────────────────────────────────

export interface ScopeChainEntry {
  col: string
  in_table?: string
  match_ids?: string[]
}

// ── useScopeChain hook ───────────────────────────────────────────────────────

/**
 * Returns a scope_chain array to pass to listRecords, or null if no
 * global filter is active that relates to this widget's table.
 *
 * Supports:
 *  - 1-hop: widget.fk_col → filter_table (direct FK)
 *  - 2-hop: widget.fk_col → intermediate → filter_table
 */
export function useScopeChain(tableInfo: Table | undefined, orgId: string): ScopeChainEntry[] | null {
  const { globalFilters, currentApp } = useAppStore()
  const filterChain: FilterChainEntry[] = currentApp?.config?.filter_chain ?? []

  const fields: Field[] = tableInfo?.fields ?? []
  const relationFields = fields.filter((f) => f.field_type === 'relation' && f.related_table_id)

  // Load all related table infos (intermediates for 2-hop + filter tables for physical names)
  const filterChainIds = filterChain.map((e) => e.table_id).filter(Boolean)
  const allRelatedIds = [...new Set([
    ...relationFields.map((f) => f.related_table_id!),
    ...filterChainIds,
  ])]
  const shouldFetch = filterChain.length > 0 && Object.keys(globalFilters).length > 0
  const relatedResults = useQueries({
    queries: allRelatedIds.map((tid) => ({
      queryKey: ['table', tid],
      queryFn: () => tablesApi.get(orgId, tid),
      staleTime: 300_000,
      enabled: !!tid && shouldFetch,
    })),
  })
  const relatedInfos: Record<string, Table> = {}
  allRelatedIds.forEach((tid, i) => {
    if (relatedResults[i]?.data) relatedInfos[tid] = relatedResults[i].data!
  })

  return useMemo(() => {
    if (!filterChain.length || !tableInfo) return null

    // Try filters from most specific (last) to least specific (first)
    for (const entry of [...filterChain].reverse()) {
      const selectedIds = globalFilters[entry.table_id]
      if (!selectedIds?.length) continue

      // Prefer physical_table_name from API; fall back to derived convention
      const filterPhysName = relatedInfos[entry.table_id]?.physical_table_name
        ?? `tbl_${entry.table_id.replace(/-/g, '_')}`

      // 0-hop: current table IS the filter table — filter by id directly
      if (tableInfo.id === entry.table_id) {
        return [{ col: 'id', match_ids: selectedIds }]
      }

      // 1-hop: current table has direct FK to filter table
      const directFk = relationFields.find((f) => f.related_table_id === entry.table_id)
      if (directFk) {
        return [
          { col: directFk.name, in_table: filterPhysName },
          { col: 'id', match_ids: selectedIds },
        ]
      }

      // 2-hop: current table → intermediate → filter table
      for (const rf of relationFields) {
        const interInfo = relatedInfos[rf.related_table_id!]
        if (!interInfo) continue
        const interFk = interInfo.fields.find(
          (f) => f.field_type === 'relation' && f.related_table_id === entry.table_id,
        )
        if (interFk) {
          return [
            { col: rf.name, in_table: interInfo.physical_table_name },
            { col: interFk.name, in_table: filterPhysName },
            { col: 'id', match_ids: selectedIds },
          ]
        }
      }
    }
    return null
  }, [tableInfo, fields, relatedInfos, globalFilters, filterChain])
}

// ── useGlobalFilteredRows ────────────────────────────────────────────────────

/**
 * For view-based widgets: after fetching raw view rows, apply the active global
 * filters client-side by detecting which column in the view holds FK values that
 * overlap with the selected IDs.
 *
 * The view SQL must include a column whose values are record IDs from a filter-
 * chain table (e.g. a `project_id` column) for this to take effect. If no
 * matching column is found for a filter level, that level is skipped silently.
 */
export function useGlobalFilteredRows(
  rows: Record<string, unknown>[],
  columns: string[],
): Record<string, unknown>[] {
  const { globalFilters, currentApp } = useAppStore()
  const filterChain: FilterChainEntry[] = currentApp?.config?.filter_chain ?? []

  return useMemo(() => {
    if (!rows.length || !filterChain.length || !Object.keys(globalFilters).length) return rows

    let filtered = rows
    for (const entry of filterChain) {
      const selectedIds = globalFilters[entry.table_id]
      if (!selectedIds?.length) continue

      const selectedSet = new Set(selectedIds)

      // Find the first column whose values overlap with the selected IDs
      const matchCol = columns.find((col) =>
        filtered.some((row) => {
          const val = row[col]
          return val != null && selectedSet.has(String(val))
        }),
      )

      if (matchCol) {
        filtered = filtered.filter((row) => {
          const val = row[matchCol]
          return val != null && selectedSet.has(String(val))
        })
      }
    }
    return filtered
  }, [rows, columns, globalFilters, filterChain])
}

// ── FilterLevelPicker ────────────────────────────────────────────────────────

interface FilterLevelPickerProps {
  orgId: string
  entry: FilterChainEntry
  parentEntry: FilterChainEntry | null
  parentIds: string[]
  selectedIds: string[]
  onSelect: (ids: string[]) => void
  disabled: boolean
  collapsed: boolean
}

function FilterLevelPicker({
  orgId, entry, parentEntry, parentIds, selectedIds, onSelect, disabled, collapsed,
}: FilterLevelPickerProps) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const containerRef = useRef<HTMLDivElement>(null)

  // Load table info to get the label field
  const { data: tableInfo } = useQuery({
    queryKey: ['table', entry.table_id],
    queryFn: () => tablesApi.get(orgId, entry.table_id),
    staleTime: 300_000,
    enabled: !!entry.table_id,
  })
  const fields = tableInfo?.fields ?? []
  const labelField = fields.find((f) => !f.is_system && !f.is_primary_key && f.field_type !== 'formula')
  const lf = labelField?.name ?? null

  // Load records for dropdown (cascaded by parent)
  // Bug fixes: use parentIds.join(',') for stable query key; support multi-select cascade
  const { data: results, isLoading: recordsLoading } = useQuery({
    queryKey: ['gf-picker', entry.table_id, lf, query, parentIds.join(',')],
    queryFn: () => tablesApi.listRecords(orgId, entry.table_id, {
      ...(query && lf ? { filter_col: lf, filter_val: query } : query ? { search: query } : {}),
      // cascade: use first selected parent ID for child dropdown scoping
      ...(entry.fk_to_parent && parentIds.length > 0
        ? { filter_col: entry.fk_to_parent, filter_val: parentIds[0] }
        : {}),
      page_size: 20,
    }),
    enabled: open && !!entry.table_id,
    staleTime: 10_000,
  })

  // Resolve labels for selected IDs
  const { data: selectedRecords } = useQuery({
    queryKey: ['gf-selected', entry.table_id, selectedIds.join(',')],
    queryFn: async () => {
      if (!selectedIds.length) return []
      const results = await Promise.all(
        selectedIds.slice(0, 10).map((id) =>
          tablesApi.getRecord(orgId, entry.table_id, id).catch(() => null),
        ),
      )
      return results.filter(Boolean) as Record<string, unknown>[]
    },
    enabled: selectedIds.length > 0 && !!lf,
    staleTime: 300_000,
  })

  const getLabel = (record: Record<string, unknown>) => {
    if (lf && record[lf] != null && record[lf] !== '') return String(record[lf])
    return String(record['id'] ?? '').slice(0, 8)
  }

  const records = results?.items ?? []
  const rect = open && containerRef.current ? containerRef.current.getBoundingClientRect() : null
  // Flip dropdown above if near bottom of viewport
  const dropdownMaxH = 192 // 48 * 4 = max-h-48
  const spaceBelow = rect ? window.innerHeight - rect.bottom : 0
  const dropTop = rect ? (spaceBelow < dropdownMaxH + 8 ? rect.top - Math.min(dropdownMaxH, records.length * 32 + 8) : rect.bottom + 2) : 0

  const toggle = (id: string) => {
    if (selectedIds.includes(id)) {
      onSelect(selectedIds.filter((s) => s !== id))
    } else {
      onSelect([...selectedIds, id])
    }
  }

  const removeChip = (id: string, e: React.MouseEvent) => {
    e.stopPropagation()
    onSelect(selectedIds.filter((s) => s !== id))
  }

  if (collapsed) {
    // Collapsed sidebar: show a dot indicator if something is selected
    return (
      <div className="flex justify-center py-1">
        <div
          className={cn('h-1.5 w-1.5 rounded-full', selectedIds.length > 0 ? 'bg-primary' : 'bg-muted-foreground/30')}
          title={`${entry.label}: ${selectedIds.length} selected`}
        />
      </div>
    )
  }

  return (
    <div ref={containerRef} className="mb-2">
      <p className="text-[10px] text-muted-foreground mb-1">{entry.label}</p>

      {/* Selected chips */}
      {selectedIds.length > 0 && (
        <div className="flex flex-wrap gap-1 mb-1">
          {(selectedRecords ?? []).map((r) => (
            <span
              key={String(r['id'])}
              className="inline-flex items-center gap-1 text-[10px] bg-primary/15 text-primary rounded px-1.5 py-0.5"
            >
              <span className="truncate max-w-[80px]">{getLabel(r)}</span>
              <button
                type="button"
                onMouseDown={(e) => removeChip(String(r['id']), e)}
                className="hover:text-primary/60"
              >
                <X className="h-2.5 w-2.5" />
              </button>
            </span>
          ))}
        </div>
      )}

      {/* Search input */}
      <div
        className={cn(
          'flex items-center gap-1 rounded-md border border-border bg-surface px-2 py-1 cursor-text',
          disabled && 'opacity-40 pointer-events-none',
        )}
        onClick={() => !disabled && setOpen(true)}
      >
        <input
          value={query}
          onChange={(e) => { setQuery(e.target.value); setOpen(true) }}
          onFocus={() => setOpen(true)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') { setOpen(false); setQuery('') }
          }}
          disabled={disabled}
          placeholder={disabled ? 'Select parent first' : `Search ${entry.label}…`}
          className="flex-1 min-w-0 text-[11px] bg-transparent border-0 outline-none text-foreground placeholder:text-muted-foreground/40"
        />
        <ChevronDown className="h-3 w-3 text-muted-foreground/50 shrink-0" />
      </div>

      {/* Dropdown portal */}
      {open && rect && createPortal(
        <>
          <div className="fixed inset-0 z-[9998]" onClick={() => { setOpen(false); setQuery('') }} />
          <div
            className="fixed z-[9999] w-52 rounded-md border border-border bg-surface shadow-lg max-h-48 overflow-y-auto"
            style={{ top: dropTop, left: rect.left }}
          >
            {recordsLoading ? (
              <div className="px-3 py-2 space-y-1.5">
                {[0, 1, 2].map((i) => <Skeleton key={i} className="h-3" />)}
              </div>
            ) : records.length === 0 ? (
              <p className="text-[11px] text-muted-foreground px-3 py-2">No results</p>
            ) : (
              records.map((r) => {
                const id = String(r['id'])
                const label = lf && r[lf] != null ? String(r[lf]) : id.slice(0, 8)
                const checked = selectedIds.includes(id)
                return (
                  <button
                    key={id}
                    type="button"
                    onClick={() => { toggle(id); setQuery('') }}
                    className={cn(
                      'w-full flex items-center gap-2 px-3 py-2 text-[11px] hover:bg-muted/40 text-left',
                      checked && 'bg-primary/10 text-primary',
                    )}
                  >
                    <div className={cn('h-3.5 w-3.5 rounded border flex items-center justify-center shrink-0',
                      checked ? 'bg-primary border-primary' : 'border-border')}
                    >
                      {checked && <div className="h-2 w-2 rounded-sm bg-white" />}
                    </div>
                    <span className="truncate">{label}</span>
                  </button>
                )
              })
            )}
          </div>
        </>,
        document.body,
      )}
    </div>
  )
}

// ── GlobalFilterPanel ────────────────────────────────────────────────────────

interface GlobalFilterPanelProps {
  orgId: string
  collapsed?: boolean
  /** `vertical` is the sidebar stack. `horizontal` is a strip under the portal
   *  header, for the nav modes that have no sidebar to live in. */
  orientation?: 'vertical' | 'horizontal'
}

export function GlobalFilterPanel({ orgId, collapsed = false, orientation = 'vertical' }: GlobalFilterPanelProps) {
  const { currentApp, globalFilters, setGlobalFilter, clearGlobalFilters } = useAppStore()
  const filterChain: FilterChainEntry[] = currentApp?.config?.filter_chain ?? []

  if (!filterChain.length) return null

  const hasAnyFilter = Object.keys(globalFilters).length > 0

  if (orientation === 'horizontal') {
    return (
      <div className="flex items-start gap-3 px-3 py-2 border-b border-border bg-card overflow-x-auto shrink-0">
        <div className="flex items-center gap-1.5 shrink-0 pt-1">
          <Filter className={cn('h-3 w-3', hasAnyFilter ? 'text-primary' : 'text-muted-foreground/60')} />
          <span className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wide">
            Global Search
          </span>
        </div>
        {filterChain.map((entry, idx) => {
          const parentEntry = idx > 0 ? filterChain[idx - 1] : null
          const parentIds = parentEntry ? (globalFilters[parentEntry.table_id] ?? []) : []
          return (
            <div key={entry.table_id} className="w-56 shrink-0">
              <FilterLevelPicker
                orgId={orgId}
                entry={entry}
                parentEntry={parentEntry}
                parentIds={parentIds}
                selectedIds={globalFilters[entry.table_id] ?? []}
                onSelect={(ids) => setGlobalFilter(entry.table_id, ids)}
                disabled={idx > 0 && parentIds.length === 0}
                collapsed={false}
              />
            </div>
          )
        })}
        {hasAnyFilter && (
          <button
            type="button"
            onClick={clearGlobalFilters}
            className="text-[10px] text-muted-foreground/60 hover:text-foreground shrink-0 pt-1"
          >
            Clear all
          </button>
        )}
      </div>
    )
  }

  if (collapsed) {
    return (
      <div className="flex flex-col items-center py-2 border-t border-border gap-1">
        <div title="Global context filters" className="p-1 text-muted-foreground/60">
          <Filter className={cn('h-4 w-4', hasAnyFilter && 'text-primary')} />
        </div>
        {filterChain.map((entry) => (
          <FilterLevelPicker
            key={entry.table_id}
            orgId={orgId}
            entry={entry}
            parentEntry={null}
            parentIds={[]}
            selectedIds={globalFilters[entry.table_id] ?? []}
            onSelect={(ids) => setGlobalFilter(entry.table_id, ids)}
            disabled={false}
            collapsed
          />
        ))}
      </div>
    )
  }

  return (
    <div className="px-3 py-3 border-t border-border">
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-1.5">
          <Filter className={cn('h-3 w-3', hasAnyFilter ? 'text-primary' : 'text-muted-foreground/60')} />
          <span className="text-[10px] font-semibold text-muted-foreground uppercase tracking-wide">
            Global Search
          </span>
        </div>
        {hasAnyFilter && (
          <button
            type="button"
            onClick={clearGlobalFilters}
            className="text-[10px] text-muted-foreground/60 hover:text-foreground"
          >
            Clear all
          </button>
        )}
      </div>

      {filterChain.map((entry, idx) => {
        const parentEntry = idx > 0 ? filterChain[idx - 1] : null
        const parentIds = parentEntry ? (globalFilters[parentEntry.table_id] ?? []) : []
        const disabled = idx > 0 && parentIds.length === 0
        return (
          <FilterLevelPicker
            key={entry.table_id}
            orgId={orgId}
            entry={entry}
            parentEntry={parentEntry}
            parentIds={parentIds}
            selectedIds={globalFilters[entry.table_id] ?? []}
            onSelect={(ids) => setGlobalFilter(entry.table_id, ids)}
            disabled={disabled}
            collapsed={false}
          />
        )
      })}
    </div>
  )
}
