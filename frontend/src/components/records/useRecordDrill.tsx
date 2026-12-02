import { useNavigate } from 'react-router-dom'
import { recordPagePath } from '@/utils/recordLabels'
import { useCallback, useState } from 'react'
import { useOpenRecord } from '@/components/dashboards/recordTarget'
import { RecordDetailPanel } from '@/components/records/RecordDetailPanel'
import type { WidgetDef } from '@/pages/dashboards/DashboardBuilderPage'

/**
 * "Clicking this thing should show me the record" — the one entry point every
 * widget uses to drill into a row.
 *
 * Two behaviours, in priority order:
 *  1. The author pointed the widget at a record page (`config.record_page_id`)
 *     → navigate there with `?record=<id>`, exactly as before. A hand-built
 *     record page is more specific than a generic drawer, so it always wins.
 *  2. Otherwise → open `RecordDetailPanel` in place.
 *
 * (2) is the point of the hook. Before it, a kanban card or a calendar chip on
 * a page with no `record_page_id` was simply inert: the click did nothing and
 * there was no way for an author to make it do anything short of building a
 * record page by hand.
 *
 * Lives here rather than in `recordTarget.ts` because it owns state and renders
 * the panel; that module is deliberately a pure, JSX-free helper.
 *
 * Usage — render `panel` anywhere inside the widget:
 *     const { openRecord, panel } = useRecordDrill(orgId, appId, widget)
 *     return <>{content}{panel}</>
 */
export function useRecordDrill(orgId: string, appId: string, widget: WidgetDef) {
  const navigateToRecordPage = useOpenRecord(orgId, appId, widget.config?.record_page_id)
  const [target, setTarget] = useState<{ tableId: string; recordId: string } | null>(null)
  const [open, setOpen] = useState(false)

  /** Always the panel, ignoring `record_page_id`. For widgets with a rung of
   *  their own between the two — a kanban card with a linked form — so they can
   *  slot the panel in as the LAST fallback rather than the first. */
  const openDetail = useCallback((tableId: string, recordId: string) => {
    if (!tableId || !recordId) return
    setTarget({ tableId, recordId })
    setOpen(true)
  }, [])

  const navigate = useNavigate()
  const openRecord = useCallback((tableId: string, recordId: string) => {
    if (navigateToRecordPage) {
      navigateToRecordPage(recordId)
      return
    }
    // No custom record page configured → the standard record page (name,
    // linked-to chips, child tabs). The published portal has no such route,
    // so it keeps the side panel.
    if (!window.location.pathname.startsWith('/published/') && tableId && recordId) {
      navigate(recordPagePath(orgId, appId, tableId, recordId))
      return
    }
    openDetail(tableId, recordId)
  }, [navigateToRecordPage, openDetail, navigate, orgId, appId])

  // `target` is kept after close so the drawer can animate out instead of
  // vanishing — the panel treats a null `recordId` as "slide away", and the
  // queries behind it are disabled but still cached.
  const panel = target ? (
    <RecordDetailPanel
      tableId={target.tableId}
      recordId={open ? target.recordId : null}
      orgId={orgId}
      onClose={() => setOpen(false)}
    />
  ) : null

  return { openRecord, openDetail, panel }
}
