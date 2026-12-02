import { useCallback, useMemo, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Filter, X } from 'lucide-react'
import { tablesApi } from '@/api/tables'
import {
  CrossFilterContext, useCrossFilterControl,
  type CrossFilterApi, type CrossFilterSelection,
} from '@/pages/dashboards/crossFilterContext'
import {
  FILTER_PARAM, FILTER_TABLE_PARAM, decodeFilterParam, describeFilters, filtersKey,
} from '@/utils/crossFilter'

/** The URL-seeded selection has no originating widget, so it applies to every
 *  widget on the page (nothing to exclude) and gets its own chip. */
const INCOMING_SOURCE = ''

/**
 * Holds the page's active chart selections — one per chart, ANDed together.
 *
 * Seeds itself from the URL (`?filters=…&filter_table=…`) so a drill-down that
 * navigated here arrives already filtered. Mount it with `key={activeTabId}` to
 * get the "switching tabs clears the selection" behaviour for free.
 */
export function CrossFilterProvider({ orgId, children }: { orgId: string; children: React.ReactNode }) {
  const location = useLocation()

  const [selections, setSelections] = useState<CrossFilterSelection[]>(() => {
    const params = new URLSearchParams(location.search)
    const filters = decodeFilterParam(params.get(FILTER_PARAM))
    const tableId = params.get(FILTER_TABLE_PARAM)
    if (!filters.length || !tableId) return []
    return [{ sourceWidgetId: INCOMING_SOURCE, tableId, filters }]
  })

  const toggle = useCallback((next: CrossFilterSelection) => {
    setSelections((prev) => {
      const rest = prev.filter((s) => s.sourceWidgetId !== next.sourceWidgetId)
      const current = prev.find((s) => s.sourceWidgetId === next.sourceWidgetId)
      // Same conditions again (or nothing left after a toggle-off) clears this
      // chart's selection but leaves the other charts' selections standing.
      if (!next.filters.length) return rest
      if (current && current.tableId === next.tableId && filtersKey(current.filters) === filtersKey(next.filters)) {
        return rest
      }
      return [...rest, next]
    })
  }, [])

  const clearSource = useCallback((sourceWidgetId: string) => {
    setSelections((prev) => prev.filter((s) => s.sourceWidgetId !== sourceWidgetId))
  }, [])

  const clear = useCallback(() => setSelections([]), [])

  const api = useMemo<CrossFilterApi>(
    () => ({ selections, toggle, clearSource, clear }),
    [selections, toggle, clearSource, clear],
  )

  return (
    <CrossFilterContext.Provider value={api}>
      <CrossFilterBar orgId={orgId} />
      {children}
    </CrossFilterContext.Provider>
  )
}

/** Chip row shown above the widget grid while anything is selected: one
 *  removable chip per chart, so it's visible that several selections stack.
 *  Renders nothing when there's no filter, leaving untouched pages unchanged. */
function CrossFilterBar({ orgId }: { orgId: string }) {
  const { selections, clear } = useCrossFilterControl()

  if (selections.length === 0) return null

  return (
    <div className="flex flex-wrap items-center gap-2 mb-3">
      <Filter className="h-3.5 w-3.5 text-primary shrink-0" />
      <span className="text-xs text-muted-foreground">
        {selections.length > 1 ? 'Filtered by charts:' : 'Filtered by chart:'}
      </span>
      {selections.map((s) => (
        <SelectionChip key={s.sourceWidgetId || '__url__'} orgId={orgId} selection={s} />
      ))}
      {selections.length > 1 && (
        <button
          onClick={clear}
          className="inline-flex items-center gap-1 h-6 px-2 rounded-full border border-border text-[11px] text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
        >
          <X className="h-3 w-3" />
          Clear all
        </button>
      )}
    </div>
  )
}

/** One chart's conditions, labelled with its table's field names. The table
 *  query is shared with the widgets' own `['table', id]` queries. */
function SelectionChip({ orgId, selection }: { orgId: string; selection: CrossFilterSelection }) {
  const { clearSource } = useCrossFilterControl()

  const { data: table } = useQuery({
    queryKey: ['table', selection.tableId],
    queryFn: () => tablesApi.get(orgId, selection.tableId),
    enabled: !!selection.tableId,
    staleTime: 300_000,
  })

  return (
    <span className="inline-flex items-center gap-1 h-6 pl-2 pr-1 rounded-full border border-primary/40 bg-primary/10 text-[11px] text-primary">
      {describeFilters(selection.filters, table)}
      <button
        onClick={() => clearSource(selection.sourceWidgetId)}
        className="p-0.5 rounded-full hover:bg-primary/20 transition-colors"
        title="Remove this filter"
      >
        <X className="h-3 w-3" />
      </button>
    </span>
  )
}
