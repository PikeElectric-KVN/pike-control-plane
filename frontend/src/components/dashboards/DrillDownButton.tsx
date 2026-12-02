import { useCallback, useMemo } from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ExternalLink } from 'lucide-react'
import { tablesApi } from '@/api/tables'
import type { WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'
import { useCrossFilterControl, useOwnCrossFilter } from '@/pages/dashboards/crossFilterContext'
import { FILTER_PARAM, FILTER_TABLE_PARAM, describeFilters, encodeFilterParam } from '@/utils/crossFilter'

/**
 * The "open the target carrying this selection" action for whichever widget
 * currently owns a selection — a chart slice, a kanban column, anything that
 * publishes one.
 *
 * Deliberately a second, labelled gesture: clicking a slice filters the page in
 * place, this navigates away with the same conditions in the URL. Renders
 * nothing when the widget has no selection or the author configured no target,
 * so widgets without one are untouched.
 */
export function WidgetDrillButton({ orgId, appId, widget }: {
  orgId: string
  appId: string
  widget: WidgetDef
}) {
  const navigate = useNavigate()
  const location = useLocation()
  const { selections } = useCrossFilterControl()
  const own = useOwnCrossFilter(widget.id)

  const cfg = widget.config ?? {}
  const drillId = cfg.drill_kind === 'data_grid' ? cfg.drill_grid_id : cfg.drill_page_id
  // A standalone data grid has no route inside the portal (only pages do), so a
  // grid target simply offers no button there rather than sending a portal user
  // at an authenticated URL. Page targets work on both surfaces.
  const inPortalPath = location.pathname.startsWith('/published/')
  const canDrill = !!drillId && !(inPortalPath && cfg.drill_kind === 'data_grid')

  // Carry everything narrowing this widget's table — its own selection plus any
  // other widget's — so the target opens on exactly the rows shown here.
  const filters = useMemo(
    () => selections.filter((s) => s.tableId === own?.tableId).flatMap((s) => s.filters),
    [selections, own?.tableId],
  )

  const { data: table } = useQuery({
    queryKey: ['table', own?.tableId],
    queryFn: () => tablesApi.get(orgId, own!.tableId),
    enabled: !!own?.tableId && canDrill,
    staleTime: 300_000,
  })

  const open = useCallback(() => {
    if (!drillId || !own) return
    const qs = `${FILTER_PARAM}=${encodeFilterParam(filters)}`
    if (cfg.drill_kind === 'data_grid') {
      navigate(`/orgs/${orgId}/apps/${appId}/data-grids/${drillId}?${qs}`)
      return
    }
    // Page target: same base-path switch InlineDataGridWidget uses, plus the
    // table id so the landing page knows which widgets the filter applies to.
    const base = inPortalPath
      ? `/published/${orgId}/${appId}/${drillId}`
      : `/orgs/${orgId}/apps/${appId}/pages/${drillId}/view`
    navigate(`${base}?${qs}&${FILTER_TABLE_PARAM}=${encodeURIComponent(own.tableId)}`)
  }, [drillId, own, filters, cfg.drill_kind, navigate, orgId, appId, inPortalPath])

  if (!own || !canDrill) return null

  return (
    <div className="flex justify-end px-3 pb-2 -mt-1">
      <button
        onClick={open}
        className="inline-flex items-center gap-1.5 text-[11px] text-primary hover:underline"
      >
        <ExternalLink className="h-3 w-3" />
        Open {cfg.drill_label || (cfg.drill_kind === 'data_grid' ? 'grid' : 'page')} with
        {' '}{describeFilters(filters, table)}
      </button>
    </div>
  )
}
