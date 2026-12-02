import { useContext, useMemo, type ReactNode } from 'react'
import { WidgetRefreshContext, normaliseRefreshSeconds } from '@/lib/widgetRefresh'

/**
 * Publishes an auto-refresh cadence to every data query rendered beneath it.
 *
 * Providers nest: the page wraps the whole grid with its default and each
 * `WidgetCard` wraps itself with its own. Passing no `seconds` keeps whatever
 * the parent provided, so "the page refreshes every 60s except this one tile,
 * which refreshes every 15" falls out of the nesting instead of needing its own
 * merge rule.
 *
 * See lib/widgetRefresh for the context, the floor and the `useAutoRefresh`
 * hook that consumes it.
 */
export function WidgetRefreshProvider({ seconds, children }: { seconds?: number; children: ReactNode }) {
  const inherited = useContext(WidgetRefreshContext)
  const value = useMemo(() => normaliseRefreshSeconds(seconds) ?? inherited, [seconds, inherited])
  return <WidgetRefreshContext.Provider value={value}>{children}</WidgetRefreshContext.Provider>
}
