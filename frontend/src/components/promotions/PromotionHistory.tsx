/** The requests made from here — status, who decided, their note, Cancel. */
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { toast } from '@/components/ui/toaster'
import { formatDateTime } from '@/utils/formatters'
import { apiError, promotionsApi, type PromotionRequest, type PromotionStatus } from '@/api/promotions'

const STATUS: Record<PromotionStatus, { label: string; variant: 'warning' | 'info' | 'success' | 'destructive' | 'secondary' }> = {
  pending: { label: 'Waiting for approval', variant: 'warning' },
  in_progress: { label: 'Being applied', variant: 'info' },
  approved: { label: 'Promoted', variant: 'success' },
  rejected: { label: 'Rejected', variant: 'destructive' },
  failed: { label: 'Failed', variant: 'destructive' },
  cancelled: { label: 'Cancelled', variant: 'secondary' },
}

export function PromotionStatusBadge({ status }: { status: PromotionStatus }) {
  const s = STATUS[status] ?? { label: status, variant: 'secondary' as const }
  return <Badge variant={s.variant}>{s.label}</Badge>
}

export function PromotionHistory({ requests }: { requests: PromotionRequest[] }) {
  const qc = useQueryClient()
  const cancel = useMutation({
    mutationFn: (id: string) => promotionsApi.cancel(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['promotions'] }),
    onError: (err) => toast({ title: 'Could not cancel', description: apiError(err, ''), variant: 'destructive' }),
  })

  if (requests.length === 0) {
    return <p className="text-xs text-muted-foreground">No promotions requested yet.</p>
  }
  return (
    <div className="divide-y divide-border rounded-md border border-border">
      {requests.map((r) => (
        <div key={r.id} className="px-3 py-2 flex items-start gap-3">
          <div className="flex-1 min-w-0 space-y-0.5">
            <div className="flex items-center gap-2 flex-wrap text-sm">
              <span className="font-medium text-foreground">
                {r.kind === 'app' ? `v${r.version_number}` : `Data model v${r.model_version}`}
              </span>
              <span className="text-muted-foreground">→ {r.target_env}</span>
              <PromotionStatusBadge status={r.status} />
            </div>
            <p className="text-[11px] text-muted-foreground">
              {r.requester_email} · {r.created_at ? formatDateTime(r.created_at) : ''}
              {r.reference_tables.length > 0 && ` · reference data: ${r.reference_tables.map((t) => t.name).join(', ')}`}
            </p>
            {r.note && <p className="text-xs text-foreground/80">“{r.note}”</p>}
            {r.decided_by && r.status !== 'pending' && (
              <p className="text-[11px] text-muted-foreground">
                {r.status === 'cancelled' ? 'Cancelled' : 'Decided'} by {r.decided_by}
                {r.decided_at ? ` · ${formatDateTime(r.decided_at)}` : ''}
                {r.decision_note ? ` — “${r.decision_note}”` : ''}
              </p>
            )}
          </div>
          {r.status === 'pending' && (
            <Button size="sm" variant="ghost" onClick={() => cancel.mutate(r.id)} isLoading={cancel.isPending && cancel.variables === r.id}>
              Cancel
            </Button>
          )}
        </div>
      ))}
    </div>
  )
}
