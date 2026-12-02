/**
 * Page-level settings that live alongside `tabs` in a dashboard's `layout`
 * JSON — `icon` and `iconColor` set the precedent, `hidden` follows it.
 *
 * Kept here rather than in DashboardBuilderPage so the portal, the pages list
 * and the custom-page builder can read the flag without importing a 3k-line
 * component (and so every writer agrees on the key name).
 *
 * `hidden` keeps the page out of navigation lists; it does NOT restrict access.
 * The page still renders for anyone who has its URL, which is exactly what a
 * drill-down or record target needs. Use roles/permissions for access control.
 *
 * `refresh_seconds` is the page's default auto-refresh cadence — "this wallboard
 * re-reads its data every minute". A widget's own `config.refresh_seconds`
 * overrides it; see `WidgetRefreshProvider`. Floored at
 * MIN_REFRESH_SECONDS so no page can poll the API on a one-second timer.
 */
export interface PageLayoutMeta {
  icon?: string
  iconColor?: string
  hidden?: boolean
  refresh_seconds?: number
}

export function isPageHidden(layout: Record<string, unknown> | null | undefined): boolean {
  return (layout as PageLayoutMeta | null | undefined)?.hidden === true
}
