import { useQuery, useMutation } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { useState } from 'react'
import { Download, ChevronLeft, ChevronRight, Shield } from 'lucide-react'
import { auditApi } from '@/api/audit'
import { membersApi } from '@/api/members'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Select } from '@/components/ui/select'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { PageHeader } from '@/components/ui/page-header'
import { formatDateTime } from '@/utils/formatters'

interface AuditRow {
  id: string
  org_id: string
  app_id: string | null
  event_category: string
  event_type: string
  actor_id: string | null
  actor_name: string | null
  actor_email: string | null
  actor_ip: string | null
  trace_id: string | null
  resource_type: string | null
  resource_id: string | null
  before_snapshot: Record<string, unknown> | null
  after_snapshot: Record<string, unknown> | null
  status: string
  created_at: string
}

const CATEGORY_OPTIONS = [
  { value: 'all', label: 'All categories' },
  { value: 'data', label: 'Data' },
  { value: 'schema', label: 'Schema' },
  { value: 'auth', label: 'Auth' },
  { value: 'workflow', label: 'Workflow' },
  { value: 'admin', label: 'Admin' },
]

const PAGE_SIZE_OPTIONS = [
  { value: '20', label: '20 rows' },
  { value: '50', label: '50 rows' },
  { value: '100', label: '100 rows' },
]

const categoryColors: Record<string, 'default' | 'info' | 'warning' | 'purple' | 'sky'> = {
  data: 'info',
  schema: 'warning',
  auth: 'default',
  workflow: 'sky',
  admin: 'purple',
}

function actorLabel(row: AuditRow): React.ReactNode {
  if (row.actor_name) return row.actor_name
  if (row.actor_email) return row.actor_email
  if (row.actor_id) return <span className="font-mono text-xs">{row.actor_id.slice(0, 8)}…</span>
  return <span className="text-muted-foreground/50">—</span>
}

export function AppAuditLogPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()

  // pagination
  const [offset, setOffset] = useState(0)
  const [limit, setLimit] = useState(20)

  // filters
  const [category, setCategory] = useState('all')
  const [actorId, setActorId] = useState('all')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')

  // detail modal
  const [selectedRow, setSelectedRow] = useState<AuditRow | null>(null)

  // reset pagination when any filter changes
  function resetPage() { setOffset(0) }

  const { data, isError, isFetching } = useQuery({
    queryKey: ['app-audit', appId, offset, limit, category, actorId, fromDate, toDate],
    queryFn: () =>
      auditApi.listApp(appId!, {
        offset,
        limit,
        ...(category !== 'all' ? { event_category: category } : {}),
        ...(actorId !== 'all' ? { actor_id: actorId } : {}),
        ...(fromDate ? { from_date: fromDate } : {}),
        ...(toDate ? { to_date: toDate } : {}),
      }),
    enabled: !!appId,
  })

  // load app members to populate the "by user" filter
  const { data: members = [] } = useQuery({
    queryKey: ['members', orgId, appId],
    queryFn: () => membersApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
    staleTime: 60_000,
  })

  const memberOptions = [
    { value: 'all', label: 'All users' },
    ...members.map((m) => ({
      value: m.user_id,
      label: m.user_full_name || m.user_email,
    })),
  ]

  const exportMutation = useMutation({
    mutationFn: () =>
      auditApi.exportApp(appId!, {
        ...(category !== 'all' ? { event_category: category } : {}),
      }),
  })

  const rows = (data?.items ?? []) as unknown as AuditRow[]
  const total = data?.total ?? 0
  const pageCount = Math.ceil(total / limit)
  const currentPage = Math.floor(offset / limit) + 1

  return (
    <div className="space-y-4">
      <PageHeader
        title="Audit Log"
        description="All changes in this app over the last 60 days"
        actions={
          <Button
            variant="outline"
            size="sm"
            onClick={() => exportMutation.mutate()}
            isLoading={exportMutation.isPending}
            title="Export current filters as CSV (requires Admin role)"
          >
            <Download className="h-4 w-4" />
            Export CSV
          </Button>
        }
      />

      {/* ── Filters ──────────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-end gap-3 rounded-lg border border-border bg-card px-4 py-3">
        <div className="w-40">
          <Select
            label="Event"
            value={category}
            onValueChange={(v) => { setCategory(v); resetPage() }}
            options={CATEGORY_OPTIONS}
          />
        </div>
        <div className="w-48">
          <Select
            label="User"
            value={actorId}
            onValueChange={(v) => { setActorId(v); resetPage() }}
            options={memberOptions}
          />
        </div>
        <div className="w-40">
          <Input
            label="From date"
            type="date"
            value={fromDate}
            onChange={(e) => { setFromDate(e.target.value); resetPage() }}
          />
        </div>
        <div className="w-40">
          <Input
            label="To date"
            type="date"
            value={toDate}
            onChange={(e) => { setToDate(e.target.value); resetPage() }}
          />
        </div>
        {(category !== 'all' || actorId !== 'all' || fromDate || toDate) && (
          <Button
            variant="ghost"
            size="sm"
            className="mb-0.5"
            onClick={() => {
              setCategory('all')
              setActorId('all')
              setFromDate('')
              setToDate('')
              resetPage()
            }}
          >
            Clear filters
          </Button>
        )}
      </div>

      {isError && (
        <p className="text-sm text-destructive">Failed to load audit events.</p>
      )}

      {/* ── Table ────────────────────────────────────────────────────────── */}
      <div className="rounded-lg border border-border bg-card overflow-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border bg-muted/50">
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground whitespace-nowrap">When</th>
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground">Category</th>
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground">Event</th>
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground">Who</th>
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground">From (IP)</th>
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground">On (Resource)</th>
              <th className="px-3 py-2.5 text-left font-medium text-muted-foreground">Status</th>
            </tr>
          </thead>
          <tbody>
            {isFetching && rows.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-10 text-center text-muted-foreground text-xs">
                  Loading…
                </td>
              </tr>
            )}
            {!isFetching && rows.length === 0 && (
              <tr>
                <td colSpan={7} className="px-3 py-12 text-center text-muted-foreground">
                  <Shield className="h-8 w-8 mx-auto mb-2 text-muted-foreground/30" />
                  <p className="text-sm">No audit events found</p>
                  <p className="text-xs mt-1">Try adjusting the filters or date range</p>
                </td>
              </tr>
            )}
            {rows.map((row) => (
              <tr
                key={row.id}
                className="border-b border-border/50 hover:bg-muted/30 cursor-pointer transition-colors"
                onClick={() => setSelectedRow(row)}
              >
                <td className="px-3 py-2.5 text-muted-foreground whitespace-nowrap text-xs">
                  {formatDateTime(row.created_at)}
                </td>
                <td className="px-3 py-2.5">
                  <Badge variant={categoryColors[row.event_category] ?? 'default'}>
                    {row.event_category}
                  </Badge>
                </td>
                <td className="px-3 py-2.5 font-mono text-xs text-foreground">
                  {row.event_type}
                </td>
                <td className="px-3 py-2.5 text-muted-foreground text-xs">
                  {actorLabel(row)}
                </td>
                <td className="px-3 py-2.5 text-muted-foreground text-xs font-mono">
                  {row.actor_ip ?? '—'}
                </td>
                <td className="px-3 py-2.5 text-muted-foreground text-xs">
                  {row.resource_type
                    ? row.resource_id
                      ? `${row.resource_type} · ${row.resource_id.slice(0, 8)}…`
                      : row.resource_type
                    : '—'}
                </td>
                <td className="px-3 py-2.5">
                  <Badge variant={row.status === 'success' ? 'success' : 'destructive'}>
                    {row.status}
                  </Badge>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* ── Pagination bar ───────────────────────────────────────────────── */}
      <div className="flex items-center justify-between gap-4 text-sm text-muted-foreground">
        <div className="flex items-center gap-2">
          <span className="text-xs">Rows per page</span>
          <div className="w-28">
            <Select
              value={String(limit)}
              onValueChange={(v) => { setLimit(Number(v)); resetPage() }}
              options={PAGE_SIZE_OPTIONS}
            />
          </div>
        </div>

        <span className="text-xs">
          {total === 0
            ? 'No results'
            : `${offset + 1}–${Math.min(offset + limit, total)} of ${total}`}
        </span>

        <div className="flex items-center gap-1">
          <Button
            variant="outline"
            size="sm"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - limit))}
          >
            <ChevronLeft className="h-4 w-4" />
            Previous
          </Button>
          <span className="text-xs px-2">
            Page {currentPage} of {Math.max(1, pageCount)}
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={offset + limit >= total}
            onClick={() => setOffset(offset + limit)}
          >
            Next
            <ChevronRight className="h-4 w-4" />
          </Button>
        </div>
      </div>

      {/* ── Event detail modal ───────────────────────────────────────────── */}
      {selectedRow && (
        <Modal
          open={!!selectedRow}
          onClose={() => setSelectedRow(null)}
          title="Event Details"
          size="lg"
        >
          <div className="space-y-4 text-sm">
            <div className="grid grid-cols-2 gap-x-6 gap-y-3">
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Event</p>
                <p className="font-mono text-xs">{selectedRow.event_type}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Category</p>
                <Badge variant={categoryColors[selectedRow.event_category] ?? 'default'}>
                  {selectedRow.event_category}
                </Badge>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">When</p>
                <p className="text-xs">{formatDateTime(selectedRow.created_at)}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Status</p>
                <Badge variant={selectedRow.status === 'success' ? 'success' : 'destructive'}>
                  {selectedRow.status}
                </Badge>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Who</p>
                {selectedRow.actor_name || selectedRow.actor_email ? (
                  <div>
                    <p className="text-xs font-medium">{selectedRow.actor_name ?? selectedRow.actor_email}</p>
                    {selectedRow.actor_name && selectedRow.actor_email && (
                      <p className="text-xs text-muted-foreground">{selectedRow.actor_email}</p>
                    )}
                  </div>
                ) : (
                  <p className="font-mono text-xs">{selectedRow.actor_id ?? '—'}</p>
                )}
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">From (IP / Source)</p>
                <p className="font-mono text-xs">{selectedRow.actor_ip ?? '—'}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Resource type</p>
                <p className="text-xs">{selectedRow.resource_type ?? '—'}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Resource ID</p>
                <p className="font-mono text-xs">{selectedRow.resource_id ?? '—'}</p>
              </div>
              {selectedRow.trace_id && (
                <div className="col-span-2">
                  <p className="text-xs text-muted-foreground mb-0.5">Trace ID</p>
                  <p className="font-mono text-xs">{selectedRow.trace_id}</p>
                </div>
              )}
            </div>

            {(selectedRow.before_snapshot || selectedRow.after_snapshot) && (
              <div className="grid grid-cols-2 gap-4">
                <div>
                  <p className="text-xs text-muted-foreground mb-1">Before</p>
                  <pre className="bg-muted rounded p-2 text-xs overflow-auto max-h-52">
                    {selectedRow.before_snapshot
                      ? JSON.stringify(selectedRow.before_snapshot, null, 2)
                      : '—'}
                  </pre>
                </div>
                <div>
                  <p className="text-xs text-muted-foreground mb-1">After</p>
                  <pre className="bg-muted rounded p-2 text-xs overflow-auto max-h-52">
                    {selectedRow.after_snapshot
                      ? JSON.stringify(selectedRow.after_snapshot, null, 2)
                      : '—'}
                  </pre>
                </div>
              </div>
            )}
          </div>
        </Modal>
      )}
    </div>
  )
}
