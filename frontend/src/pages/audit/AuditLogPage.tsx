import { useQuery, useMutation } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { useState } from 'react'
import { Download } from 'lucide-react'
import { auditApi } from '@/api/audit'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Select } from '@/components/ui/select'
import { Modal } from '@/components/ui/modal'
import { PageHeader } from '@/components/ui/page-header'
import { formatDateTime } from '@/utils/formatters'

// Backend field names differ slightly from frontend type
interface BackendAuditEvent {
  id: string
  org_id: string
  app_id: string | null
  event_category: string
  event_type: string
  actor_id: string | null
  actor_name: string | null
  actor_email: string | null
  resource_type: string | null
  resource_id: string | null
  before_snapshot: Record<string, unknown> | null
  after_snapshot: Record<string, unknown> | null
  status: string
  trace_id: string | null
  actor_ip: string | null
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

const categoryColors: Record<string, 'default' | 'info' | 'warning' | 'purple' | 'sky'> = {
  data: 'info',
  schema: 'warning',
  auth: 'default',
  workflow: 'sky',
  admin: 'purple',
}

export function AuditLogPage() {
  const { orgId } = useParams<{ orgId: string }>()
  const [offset, setOffset] = useState(0)
  const limit = 25
  const [category, setCategory] = useState('all')
  const [selectedEvent, setSelectedEvent] = useState<BackendAuditEvent | null>(null)

  const { data, isError } = useQuery({
    queryKey: ['audit', orgId, offset, limit, category],
    queryFn: () =>
      auditApi.list(orgId!, {
        offset,
        limit,
        ...(category && category !== 'all' ? { event_category: category } : {}),
      }),
    enabled: !!orgId,
  })

  const exportMutation = useMutation({
    mutationFn: () =>
      auditApi.export(orgId!, {
        ...(category && category !== 'all' ? { event_category: category } : {}),
      }),
  })

  const events = (data?.items ?? []) as unknown as BackendAuditEvent[]
  const total = data?.total ?? 0

  return (
    <div>
      <PageHeader
        title="Audit Log"
        description="Track all activity across your organization"
        actions={
          <div className="flex items-center gap-2">
            <Select
              value={category}
              onValueChange={(v) => { setCategory(v); setOffset(0) }}
              options={CATEGORY_OPTIONS}
            />
            <Button
              variant="outline"
              size="sm"
              onClick={() => exportMutation.mutate()}
              isLoading={exportMutation.isPending}
              title="Export visible events as CSV (requires Admin or org admin role)"
            >
              <Download className="h-4 w-4" />
              Export CSV
            </Button>
          </div>
        }
      />

      {isError && (
        <p className="text-sm text-destructive mb-4">Failed to load audit events.</p>
      )}

      <div className="rounded-lg border border-border bg-card overflow-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b border-border bg-muted/50">
              <th className="px-3 py-2 text-left font-medium text-muted-foreground">Time</th>
              <th className="px-3 py-2 text-left font-medium text-muted-foreground">Category</th>
              <th className="px-3 py-2 text-left font-medium text-muted-foreground">Event</th>
              <th className="px-3 py-2 text-left font-medium text-muted-foreground">Actor</th>
              <th className="px-3 py-2 text-left font-medium text-muted-foreground">Resource</th>
              <th className="px-3 py-2 text-left font-medium text-muted-foreground">Status</th>
            </tr>
          </thead>
          <tbody>
            {events.map((event) => (
              <tr
                key={event.id}
                className="border-b border-border/50 hover:bg-muted/30 cursor-pointer"
                onClick={() => setSelectedEvent(event)}
              >
                <td className="px-3 py-2 text-muted-foreground whitespace-nowrap">
                  {formatDateTime(event.created_at)}
                </td>
                <td className="px-3 py-2">
                  <Badge variant={categoryColors[event.event_category] ?? 'default'}>
                    {event.event_category}
                  </Badge>
                </td>
                <td className="px-3 py-2 font-mono text-xs text-foreground">
                  {event.event_type}
                </td>
                <td className="px-3 py-2 text-muted-foreground">
                  {event.actor_name
                    ? event.actor_name
                    : event.actor_email
                      ? event.actor_email
                      : event.actor_id
                        ? <span className="font-mono text-xs">{event.actor_id.slice(0, 8) + '…'}</span>
                        : '—'}
                </td>
                <td className="px-3 py-2 text-muted-foreground">
                  {event.resource_type ?? '—'}
                </td>
                <td className="px-3 py-2">
                  <Badge variant={event.status === 'success' ? 'success' : 'destructive'}>
                    {event.status}
                  </Badge>
                </td>
              </tr>
            ))}
            {events.length === 0 && !isError && (
              <tr>
                <td colSpan={6} className="px-3 py-12 text-center text-muted-foreground">
                  No events found
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      {total > limit && (
        <div className="flex items-center justify-between mt-4 text-sm text-muted-foreground">
          <span>
            Showing {offset + 1}–{Math.min(offset + limit, total)} of {total}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - limit))}>
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={offset + limit >= total}
              onClick={() => setOffset(offset + limit)}
            >
              Next
            </Button>
          </div>
        </div>
      )}

      {selectedEvent && (
        <Modal
          open={!!selectedEvent}
          onClose={() => setSelectedEvent(null)}
          title="Event Details"
          size="lg"
        >
          <div className="space-y-3 text-sm">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Event Type</p>
                <p className="font-mono text-xs">{selectedEvent.event_type}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Category</p>
                <Badge variant={categoryColors[selectedEvent.event_category] ?? 'default'}>
                  {selectedEvent.event_category}
                </Badge>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Actor</p>
                {selectedEvent.actor_name || selectedEvent.actor_email ? (
                  <p>
                    {selectedEvent.actor_name ?? selectedEvent.actor_email}
                    {selectedEvent.actor_id && (
                      <span className="block font-mono text-xs text-muted-foreground">{selectedEvent.actor_id}</span>
                    )}
                  </p>
                ) : (
                  <p className="font-mono text-xs">{selectedEvent.actor_id ?? '—'}</p>
                )}
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">IP Address</p>
                <p>{selectedEvent.actor_ip ?? '—'}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Resource</p>
                <p>{selectedEvent.resource_type ?? '—'}{selectedEvent.resource_id && ` (${selectedEvent.resource_id.slice(0, 8)}…)`}</p>
              </div>
              <div>
                <p className="text-xs text-muted-foreground mb-0.5">Trace ID</p>
                <p className="font-mono text-xs">{selectedEvent.trace_id ?? '—'}</p>
              </div>
            </div>
            {selectedEvent.before_snapshot && (
              <div>
                <p className="text-xs text-muted-foreground mb-1">Before</p>
                <pre className="bg-muted rounded p-2 text-xs overflow-auto max-h-40">
                  {JSON.stringify(selectedEvent.before_snapshot, null, 2)}
                </pre>
              </div>
            )}
            {selectedEvent.after_snapshot && (
              <div>
                <p className="text-xs text-muted-foreground mb-1">After</p>
                <pre className="bg-muted rounded p-2 text-xs overflow-auto max-h-40">
                  {JSON.stringify(selectedEvent.after_snapshot, null, 2)}
                </pre>
              </div>
            )}
          </div>
        </Modal>
      )}
    </div>
  )
}
