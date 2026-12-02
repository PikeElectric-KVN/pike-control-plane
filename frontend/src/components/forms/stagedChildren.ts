/** Child rows entered on a form before the parent record exists.
 *
 *  The child grids are scoped by `<fk> === <parent id>`, so in create mode
 *  there is nothing to scope by and they used to be replaced outright by
 *  "Save the parent record first". Entering a parent and its children in one
 *  pass is the most common data-entry shape in this product, so instead the
 *  grids run in `deferCreate` mode: they stage rows and hand them here, and
 *  the form POSTs them once its own save returns an id.
 *
 *  Shared by `FormEntryPage` and `FormPopupModal`.
 */
import { useState } from 'react'
import type { QueryClient } from '@tanstack/react-query'
import { offlineCreateRecord } from '@/lib/offlineRecords'

/** Best-effort message out of whatever the records API threw. */
function errorMessage(e: unknown): string {
  const err = e as { message?: string; response?: { data?: { detail?: unknown } } }
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string' && detail) return detail
  return err?.message ?? 'Failed to save.'
}

/** What a staged attachment needs before its rows can be written. */
export interface ChildCommitPlan {
  attachmentId: string
  childTableId: string
  fkColumn: string
}

export interface ChildCommitResult {
  attempted: number
  failed: number
  /** Rows that didn't save, keyed by attachment id, so the host can hand them
   *  back to the grid as staged rows for the user to fix. */
  failedRows: Record<string, Record<string, unknown>[]>
  /** First server message per attachment — enough to say what went wrong
   *  without stacking one banner per row. */
  messages: Record<string, string>
}

export function useStagedChildren() {
  const [stagedChildren, setStagedChildren] = useState<Record<string, Record<string, unknown>[]>>({})

  /** `onStagedRowsChange` handler for one attachment. */
  const setRowsFor = (attachmentId: string) => (rows: Record<string, unknown>[]) => {
    setStagedChildren((prev) => {
      // Dropping the key entirely when a grid goes empty keeps `stagedCount`
      // and the dirty check from being fooled by leftover empty arrays.
      if (rows.length === 0) {
        if (!(attachmentId in prev)) return prev
        const next = { ...prev }
        delete next[attachmentId]
        return next
      }
      return { ...prev, [attachmentId]: rows }
    })
  }

  const stagedCount = Object.values(stagedChildren).reduce((n, rows) => n + rows.length, 0)

  const clearStaged = () => setStagedChildren({})

  /** POST every staged row against a parent that now exists. Goes through
   *  `offlineCreateRecord` so entry from the published portal still queues.
   *  Rows are written one at a time per attachment: a mid-list failure must
   *  not take the rest of the list with it. */
  const commitStagedChildren = async (
    qc: QueryClient,
    orgId: string,
    parentId: string,
    plans: ChildCommitPlan[],
  ): Promise<ChildCommitResult> => {
    const result: ChildCommitResult = { attempted: 0, failed: 0, failedRows: {}, messages: {} }
    for (const plan of plans) {
      const rows = stagedChildren[plan.attachmentId] ?? []
      for (const row of rows) {
        result.attempted++
        try {
          await offlineCreateRecord(qc, orgId, plan.childTableId, {
            ...row,
            [plan.fkColumn]: parentId,
          })
        } catch (e) {
          result.failed++
          ;(result.failedRows[plan.attachmentId] ??= []).push(row)
          result.messages[plan.attachmentId] ??= errorMessage(e)
        }
      }
    }
    return result
  }

  return { stagedChildren, setRowsFor, stagedCount, clearStaged, commitStagedChildren }
}

/** "Record saved. 2 of 5 related rows could not be saved — fix them below and
 *  click Save." Nothing is silently dropped, and the user retries only the
 *  rows that actually failed. */
export function partialChildFailureMessage(result: ChildCommitResult): string {
  return `Record saved. ${result.failed} of ${result.attempted} related row`
    + `${result.attempted === 1 ? '' : 's'} could not be saved — fix them below and click Save.`
}
