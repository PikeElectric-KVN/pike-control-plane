import { createContext, useContext } from 'react'

/**
 * Auto-refresh cadence for the widget that is currently rendering.
 *
 * A page or an individual widget can ask to re-read its data on a timer
 * (`config.refresh_seconds` on the widget, `refresh_seconds` in the page's
 * layout meta). Rather than thread that number through every data hook and
 * every widget prop, `WidgetRefreshProvider` puts it on this context and the
 * hooks that actually fetch rows read it back as a TanStack Query
 * `refetchInterval`.
 *
 * Outside a provider the value is `undefined`, so every caller that isn't on a
 * dashboard — the record detail panel, the table page, the form runner — keeps
 * exactly the fetching behaviour it had before.
 *
 * The provider component lives in components/dashboards/WidgetRefreshProvider
 * rather than here: a module that exports both a component and plain functions
 * breaks fast refresh.
 */
export const MIN_REFRESH_SECONDS = 15

export const WidgetRefreshContext = createContext<number | undefined>(undefined)

/** A positive cadence in whole seconds, floored at MIN_REFRESH_SECONDS, or
 *  `undefined` for "no timer" — which is what 0, a blank and any non-number
 *  all mean.
 *
 *  The floor is not a suggestion: an AI-authored page asking for
 *  `refresh_seconds: 1` would hammer the API from every open tab, so anything
 *  smaller is raised rather than rejected. */
export function normaliseRefreshSeconds(value: unknown): number | undefined {
  if (value === null || value === undefined || value === '') return undefined
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n) || n <= 0) return undefined
  return Math.max(MIN_REFRESH_SECONDS, Math.round(n))
}

/** `refetchInterval` for a data query inside a widget: milliseconds, or `false`
 *  when nobody asked for a timer. */
export function useWidgetRefetchInterval(): number | false {
  const seconds = useContext(WidgetRefreshContext)
  return seconds ? seconds * 1000 : false
}

/** Spread into a `useQuery` options object on a widget's DATA query — the rows,
 *  the count, the chart's result set. Not the definition queries (the report,
 *  the table's field list): re-polling a schema on a timer buys nothing and
 *  multiplies the request count.
 *
 *  `refetchIntervalInBackground: false` is TanStack's default, spelled out at
 *  every call site so a page left open on a second monitor visibly stops
 *  polling while the tab is hidden. */
export function useAutoRefresh(): { refetchInterval: number | false; refetchIntervalInBackground: boolean } {
  return { refetchInterval: useWidgetRefetchInterval(), refetchIntervalInBackground: false }
}
