/** One embedded child grid on a form, with the header band and collapse
 *  control around it. Shared by `FormEntryPage` and `FormPopupModal` so the
 *  two renderers can't drift.
 *
 *  Replaces the bare fixed-height box the attachments used to render as: the
 *  grid arrived with no label of its own, and a two-row child table reserved a
 *  half-screen of whitespace regardless.
 */
import { useState } from 'react'
import { Table2, ChevronDown, ChevronRight, AlertCircle } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { DataGridViewPage } from '@/pages/data-grids/DataGridViewPage'
import { useOpenRecord } from '@/components/dashboards/recordTarget'

/** Collapse state is per attachment and per tab session — long enough that
 *  collapsing a section stays collapsed while the user works through a batch
 *  of records, short enough that it doesn't follow them forever. */
const collapseKey = (attachmentId: string) => `kbase.childGrid.collapsed.${attachmentId}`

function readCollapsed(attachmentId: string): boolean {
  try {
    return sessionStorage.getItem(collapseKey(attachmentId)) === '1'
  } catch {
    // Private-mode / blocked storage — not worth failing a render over.
    return false
  }
}

export function ChildGridSection({
  attachmentId, label, orgId, appId, gridId, parentRecordId, parentFkColumn,
  deferCreate, onStagedRowsChange, initialStagedRows, errorNote, recordPageId,
}: {
  attachmentId: string
  label: string
  orgId?: string
  appId?: string
  gridId: string
  /** Undefined in create mode — pair with `deferCreate` to stage rows. */
  parentRecordId?: string
  parentFkColumn: string
  deferCreate?: boolean
  onStagedRowsChange?: (rows: Record<string, unknown>[]) => void
  /** Rows to re-stage on mount — a retry after a partial save failure. */
  initialStagedRows?: Record<string, unknown>[]
  /** Set after a partial save failure, e.g. "2 rows could not be saved". */
  errorNote?: string | null
  /** The child table's record page: each row opens on it (the attachment's
   *  `record_page_id`). Unset: the grid's default open target. */
  recordPageId?: string | null
}) {
  const openRecord = useOpenRecord(orgId ?? '', appId ?? '', recordPageId ?? undefined)
  const [collapsed, setCollapsed] = useState(() => readCollapsed(attachmentId))
  const [count, setCount] = useState<number | null>(null)

  const toggle = () => {
    setCollapsed((prev) => {
      const next = !prev
      try { sessionStorage.setItem(collapseKey(attachmentId), next ? '1' : '0') } catch { /* ignore */ }
      return next
    })
  }

  return (
    <div className="rounded-lg border border-border bg-card overflow-hidden flex flex-col">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={!collapsed}
        className="flex items-center gap-2 px-3 py-2 text-left border-b border-border bg-surface/60 hover:bg-surface transition-colors"
      >
        {collapsed
          ? <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          : <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
        <Table2 className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
        <span className="text-sm font-medium text-foreground truncate">{label}</span>
        {count !== null && <Badge variant="secondary">{count}</Badge>}
        {deferCreate && (
          <span className="text-[11px] text-muted-foreground">saved with the form</span>
        )}
        {errorNote && (
          <span className="flex items-center gap-1 text-[11px] text-destructive ml-auto shrink-0">
            <AlertCircle className="h-3 w-3" />
            {errorNote}
          </span>
        )}
      </button>

      {/* Sized by its content up to a ceiling, rather than always 420px. */}
      {!collapsed && (
        <div className="flex flex-col p-4 min-h-[220px] max-h-[420px]">
          <DataGridViewPage
            embedded
            hideHeader
            orgId={orgId}
            appId={appId}
            gridId={gridId}
            parentRecordId={parentRecordId}
            parentFkColumn={parentFkColumn}
            deferCreate={deferCreate}
            onStagedRowsChange={onStagedRowsChange}
            initialStagedRows={initialStagedRows}
            onRecordCountChange={setCount}
            onOpenRecord={openRecord}
          />
        </div>
      )}
    </div>
  )
}
