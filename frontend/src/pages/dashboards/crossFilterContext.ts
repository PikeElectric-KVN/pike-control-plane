import { createContext, useContext, useMemo } from 'react'
import type { ColumnFilter } from '@/types/savedView'
import { filtersKey } from '@/utils/crossFilter'

// Dashboard cross-filtering: clicking a slice on a chart widget publishes a
// selection here, and every other widget on the page whose source is the SAME
// table narrows to it. Several charts can hold selections at once — they AND
// together, so clicking "Blocked" on one chart and "North" on another leaves
// the page showing blocked jobs in the north. Kept in its own module (no
// components) so Fast Refresh keeps working in DashboardViewPage — same reason
// publishedContexts.ts exists.

/** One chart's selection. `sourceWidgetId` is the chart that published it: that
 *  widget deliberately does NOT filter itself, or it would collapse to the one
 *  slice you just clicked. Each widget holds at most one selection, which may
 *  carry several conditions (a category plus a series, or a multi-value `in`). */
export interface CrossFilterSelection {
  sourceWidgetId: string
  tableId: string
  filters: ColumnFilter[]
}

export interface CrossFilterApi {
  /** Every chart selection currently active on the page, ANDed by consumers. */
  selections: CrossFilterSelection[]
  /** Publish (or replace) the selection for `next.sourceWidgetId`. Handing it
   *  the identical conditions clears that chart's selection — clicking the same
   *  slice twice. Passing empty `filters` clears it too. */
  toggle: (next: CrossFilterSelection) => void
  /** Drop one chart's selection, leaving the others in place. */
  clearSource: (sourceWidgetId: string) => void
  /** Drop every selection on the page. */
  clear: () => void
}

/** Inert default so widgets rendered outside a provider — the chart builder
 *  preview, a page widget in some other host — behave exactly as before. */
const NOOP: CrossFilterApi = {
  selections: [], toggle: () => {}, clearSource: () => {}, clear: () => {},
}

export const CrossFilterContext = createContext<CrossFilterApi>(NOOP)

export function useCrossFilterControl(): CrossFilterApi {
  return useContext(CrossFilterContext)
}

const EMPTY: ColumnFilter[] = []

/** Conditions this widget should apply: every selection that targets the same
 *  table and came from a different widget, flattened into one ANDed list. */
export function useCrossFilterFor(
  tableId: string | null | undefined,
  widgetId: string,
): ColumnFilter[] {
  const { selections } = useContext(CrossFilterContext)
  const filters = tableId
    ? selections
      .filter((s) => s.tableId === tableId && s.sourceWidgetId !== widgetId)
      .flatMap((s) => s.filters)
    : EMPTY
  // Memoised on the serialised conditions so consumers can safely use the
  // result as a hook dependency / query-key input without re-running per render.
  const key = filters.length ? filtersKey(filters) : ''
  return useMemo(() => (key ? filters : EMPTY), [key])  // eslint-disable-line react-hooks/exhaustive-deps
}

/** This widget's own selection, or `null` — what a chart highlights and what its
 *  drill-down button opens. */
export function useOwnCrossFilter(widgetId: string): CrossFilterSelection | null {
  const { selections } = useContext(CrossFilterContext)
  return selections.find((s) => s.sourceWidgetId === widgetId) ?? null
}
