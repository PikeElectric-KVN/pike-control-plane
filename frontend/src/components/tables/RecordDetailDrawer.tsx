/**
 * Back-compat shim. The drawer moved to `components/records/RecordDetailPanel`
 * when it stopped being a table-page-only component: widgets (calendar chips,
 * kanban cards, timeline bars) now open the same surface from a record id
 * alone, so it no longer belongs under `components/tables`.
 *
 * Kept so the table page's import keeps working. New callers should import
 * `RecordDetailPanel` directly — it accepts `recordId` and `orgId`, which this
 * signature does not.
 */
import type { Field, TableRecord } from '@/types'
import { RecordDetailPanel } from '@/components/records/RecordDetailPanel'

export function RecordDetailDrawer(props: {
  record: TableRecord | null
  fields: Field[]
  tableId: string
  onClose: () => void
}) {
  return <RecordDetailPanel {...props} />
}
