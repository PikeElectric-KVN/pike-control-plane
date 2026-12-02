import { useCallback } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import type { WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'

/**
 * "Open this one record" navigation — the record-level counterpart to the
 * selection-level drill in DrillDownButton.
 *
 * A kanban card or a grid row identifies a single record, so it navigates with
 * `?record=<id>` to a page whose form hydrates from that param
 * (`record_source: 'url'`, what ai_builder.create_record_page sets up). That is
 * a different payload from a slice/column drill, which carries `?filters=` and
 * opens a *list* narrowed to a selection — hence the two separate targets.
 *
 * Returns `undefined` when the widget has no record page configured, so callers
 * can pass it straight through as an optional handler.
 */
/** A record page opened on one row. The same page lives under
 *  /published/<org>/<app>/ in the portal. */
export function recordPageUrl(
  orgId: string, appId: string, recordPageId: string, recordId: string, inPortal: boolean,
): string {
  const base = inPortal
    ? `/published/${orgId}/${appId}/${recordPageId}`
    : `/orgs/${orgId}/apps/${appId}/pages/${recordPageId}/view`
  return `${base}?record=${encodeURIComponent(recordId)}`
}

export function useOpenRecord(
  orgId: string,
  appId: string,
  recordPageId: string | undefined,
): ((recordId: string) => void) | undefined {
  const navigate = useNavigate()
  const location = useLocation()
  const inPortalPath = location.pathname.startsWith('/published/')

  const open = useCallback((recordId: string) => {
    if (!recordPageId) return
    navigate(recordPageUrl(orgId, appId, recordPageId, recordId, inPortalPath))
  }, [recordPageId, inPortalPath, orgId, appId, navigate])

  return recordPageId ? open : undefined
}

/**
 * "Open whatever is behind this widget" — its configured drill target, with no
 * selection attached. A KPI tile has nothing to select, so the whole tile
 * becomes the affordance; `WidgetDrillButton` covers the case where a widget
 * *does* have a selection to carry along as `?filters=`.
 *
 * Returns `undefined` when no target is configured, or when a data-grid target
 * is asked for inside the portal — the portal has no standalone grid route, and
 * sending an anonymous visitor at an authenticated URL would be worse than
 * showing no affordance.
 */
export function useStaticDrillTarget(
  orgId: string,
  appId: string,
  widget: WidgetDef,
): (() => void) | undefined {
  const navigate = useNavigate()
  const location = useLocation()
  const cfg = widget.config ?? {}
  const drillId = cfg.drill_kind === 'data_grid' ? cfg.drill_grid_id : cfg.drill_page_id
  const inPortalPath = location.pathname.startsWith('/published/')

  const open = useCallback(() => {
    if (!drillId) return
    if (cfg.drill_kind === 'data_grid') {
      navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${drillId}`)
      return
    }
    navigate(inPortalPath
      ? `/published/${orgId}/${appId}/${drillId}`
      : `/orgs/${orgId}/apps/${appId}/pages/${drillId}/view`)
  }, [drillId, cfg.drill_kind, navigate, orgId, appId, inPortalPath])

  const canDrill = !!drillId && !(inPortalPath && cfg.drill_kind === 'data_grid')
  return canDrill ? open : undefined
}

/** The form id of a page's record-page form widget — a `form` widget with
 *  `config.record_source === 'url'`, the one that reads `?record=` — or null.
 *  Mirrors `_url_form_source` in builder_handlers.py. */
export function recordPageFormId(layout: unknown): string | null {
  const tabs = ((layout as { tabs?: unknown[] } | null)?.tabs ?? []) as Array<{
    rows?: Array<{ cells?: Array<{ widget?: unknown }> }>
    widgets?: unknown[]
  }>
  for (const tab of tabs) {
    const cells = (tab.rows ?? []).flatMap((r) => (r.cells ?? []).map((c) => c.widget))
    for (const w of [...cells, ...(tab.widgets ?? [])]) {
      const widget = w as { type?: string; source_id?: string; config?: { record_source?: string } } | null
      if (widget?.type === 'form' && widget.config?.record_source === 'url' && widget.source_id) {
        return widget.source_id
      }
    }
  }
  return null
}
