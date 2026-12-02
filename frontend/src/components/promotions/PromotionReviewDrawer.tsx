/**
 * Review one upstream promotion request and decide it (target side, super admin).
 *
 * Shows what approving would do HERE — target org, create or update, the data
 * model action, the app plan, workflows kept / arriving off / no longer in the
 * app, and the code that becomes active on arrival (tools, agents, MCP
 * servers) — computed by the same planners the import screens use.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-react'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Textarea } from '@/components/ui/input'
import { toast } from '@/components/ui/toaster'
import { ModelPlanDiff } from '@/pages/tables/DataModelModals'
import { ImportIssues, ImportPlanDiff } from '@/pages/home/ImportAppModal'
import { apiError, promotionAdminApi, type PromotionLog } from '@/api/promotions'

const MODEL_ACTION: Record<string, string> = {
  import: 'Converge the tables onto the promoted model and stamp its version',
  records_only: 'Already at this model version — only the reference rows are loaded',
  skip_ahead: 'This org is ahead of the promoted model — it is left as it is',
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="space-y-1.5">
      <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">{title}</p>
      {children}
    </div>
  )
}

/** Render with `key={requestId}` so each request starts from a clean state. */
export function PromotionReviewDrawer({ requestId, onClose }: { requestId: string | null; onClose: () => void }) {
  const qc = useQueryClient()
  const [orgId, setOrgId] = useState<string | null>(null)
  const [rejecting, setRejecting] = useState(false)
  const [note, setNote] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<PromotionLog | null>(null)

  const { data: plan, isFetching, error: planError } = useQuery({
    queryKey: ['promotion-plan', requestId, orgId],
    queryFn: () => promotionAdminApi.plan(requestId!, orgId),
    enabled: !!requestId,
  })

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['promotion-inbox'] })
    qc.invalidateQueries({ queryKey: ['promotion-history'] })
    qc.invalidateQueries({ queryKey: ['promotion-inbox-count'] })
  }

  const approve = useMutation({
    mutationFn: () => promotionAdminApi.approve(requestId!, plan?.org?.id ?? orgId),
    onSuccess: (log) => { setDone(log); refresh() },
    onError: (err) => { setError(apiError(err, 'Approving failed.')); refresh() },
  })
  const reject = useMutation({
    mutationFn: () => promotionAdminApi.reject(requestId!, note),
    onSuccess: (log) => {
      refresh()
      toast({ title: 'Rejected', description: `${log.app_name ?? 'Data model'} — the requester will see your note.` })
      onClose()
    },
    onError: (err) => setError(apiError(err, 'Rejecting failed.')),
  })

  const req = plan?.request
  const what = req ? (req.kind === 'app' ? `${req.app_name} v${req.version_number}` : `Data model v${req.model_version}`) : ''
  const blocked = !plan || plan.blockers.length > 0 || !plan.org
  const wf = plan?.app?.workflows
  const risky = plan?.app?.risky
  const anyRisky = !!risky && (risky.tools.length + risky.agents.length + risky.mcp_servers.length) > 0

  return (
    <Modal open={!!requestId} onClose={onClose} size="xl" title={what ? `Review: ${what}` : 'Review promotion'}
      description={req ? `From ${req.org_name} (${req.org_slug}) · requested by ${req.requester_email}` : undefined}>
      <div className="space-y-5 max-h-[70vh] overflow-y-auto pr-1">
        {planError && <p className="text-sm text-destructive">{apiError(planError, 'Could not load the request from the upstream.')}</p>}
        {!plan && isFetching && <p className="text-sm text-muted-foreground">Asking the upstream…</p>}

        {done ? (
          <div className="space-y-3">
            <div className="flex items-center gap-2 text-success text-sm">
              <CheckCircle2 className="h-4 w-4" />
              {what} {done.mode === 'create' ? 'was created' : done.mode === 'update' ? 'was updated' : 'landed'} in {plan?.org?.name}.
              {done.report_status !== 'sent' && <span className="text-warning"> The upstream has not been told yet — it will be retried.</span>}
            </div>
            {(() => {
              const kb = done.result?.knowledge_bases as { added?: number; updated?: number; pending?: number } | undefined
              if (!kb || !(kb.added || kb.updated)) return null
              return (
                <p className="text-xs text-muted-foreground">
                  Knowledge bases: {kb.added ?? 0} document(s) added, {kb.updated ?? 0} updated
                  {kb.pending ? ` · ${kb.pending} being embedded now with this environment's AI settings` : ' · all searchable'}.
                </p>
              )
            })()}
            {(done.result?.issues?.length ?? 0) > 0 && (
              <ImportIssues issues={done.result?.issues ?? []} appName={done.app_name ?? 'The data model'} />
            )}
            {done.mode !== 'model' && (
              <p className="text-xs text-muted-foreground">
                Members, integrations and secrets don't travel — set them up in the app here. New workflows are off until you turn them on.
              </p>
            )}
          </div>
        ) : plan && req && (
          <>
            {req.note && (
              <div className="rounded-md border border-border bg-surface px-3 py-2 text-sm">“{req.note}”</div>
            )}

            <Section title="Into organization">
              <select
                value={plan.org?.id ?? ''}
                onChange={(e) => setOrgId(e.target.value || null)}
                className="w-full h-9 px-2 text-sm bg-surface border border-border rounded-md text-foreground"
              >
                <option value="">— choose —</option>
                {plan.org_candidates.map((o) => <option key={o.id} value={o.id}>{o.name} ({o.slug})</option>)}
              </select>
            </Section>

            {plan.blockers.map((b) => (
              <div key={b.code} className="flex items-start gap-2 rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
                <XCircle className="h-3.5 w-3.5 mt-0.5 shrink-0" />{b.message}
              </div>
            ))}
            {plan.warnings.map((b) => (
              <div key={b.code} className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-warning">
                <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />{b.message}
              </div>
            ))}

            {plan.app && (
              <Section title="App">
                <p className="text-sm">
                  <Badge variant={plan.app.mode === 'create' ? 'info' : 'warning'}>{plan.app.mode === 'create' ? 'Create' : 'Update'}</Badge>{' '}
                  {plan.app.match
                    ? <>Replaces the app definition of <b>{plan.app.match.name}</b> (matched by {plan.app.match.how}).</>
                    : <>A new app named <b>{req.app_name}</b>; only you get access at first.</>}
                </p>
                <ImportPlanDiff plan={plan.app.plan} loading={isFetching} />
              </Section>
            )}

            {plan.data_model && (
              <Section title="Data model">
                <p className="text-sm">
                  v{plan.data_model.incoming} → here {plan.data_model.target_version ? `v${plan.data_model.target_version}` : 'unversioned'}:{' '}
                  {MODEL_ACTION[plan.data_model.action]}.
                </p>
                {plan.data_model.action === 'import' && plan.data_model.plan && <ModelPlanDiff plan={plan.data_model.plan} />}
                {plan.data_model.reference_tables.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    Reference rows (added or updated by id, never deleted): {plan.data_model.reference_tables.map((t) => t.name).join(', ')}
                  </p>
                )}
              </Section>
            )}

            {wf && (wf.kept.length + wf.new_off.length + wf.removed.length + wf.ambiguous.length > 0) && (
              <Section title="Workflows">
                <ul className="text-xs space-y-0.5">
                  {wf.kept.map((w) => (
                    <li key={w.name}>✓ <b>{w.name}</b> — kept, stays {w.is_active ? 'on' : 'off'} (history and pending approvals kept)</li>
                  ))}
                  {wf.new_off.map((n) => <li key={n} className="text-info">+ <b>{n}</b> — new, arrives off</li>)}
                  {wf.removed.map((n) => <li key={n} className="text-destructive">− <b>{n}</b> — no longer in the app, removed</li>)}
                  {wf.ambiguous.map((n) => <li key={n} className="text-warning">? <b>{n}</b> — name used twice here; treated as new</li>)}
                </ul>
              </Section>
            )}

            {anyRisky && (
              <Section title="Active on arrival">
                <div className="flex items-start gap-2 rounded-md border border-info/30 bg-info/5 px-3 py-2 text-xs text-info">
                  <Info className="h-3.5 w-3.5 mt-0.5 shrink-0" />
                  <span>
                    These run code or call out, and are live as soon as this lands:
                    {risky!.tools.length > 0 && <> tools: <b>{risky!.tools.join(', ')}</b>.</>}
                    {risky!.agents.length > 0 && <> agents: <b>{risky!.agents.join(', ')}</b>.</>}
                    {risky!.mcp_servers.length > 0 && <> MCP servers: <b>{risky!.mcp_servers.join(', ')}</b>.</>}
                  </span>
                </div>
              </Section>
            )}

            {rejecting && (
              <Textarea label="Why? (the requester sees this)" value={note} onChange={(e) => setNote(e.target.value)} autoFocus />
            )}
          </>
        )}
        {error && <p className="text-xs text-destructive">{error}</p>}
      </div>

      <div className="flex justify-end gap-2 border-t border-border pt-4 mt-4">
        {done ? (
          <Button onClick={onClose}>Close</Button>
        ) : rejecting ? (
          <>
            <Button variant="outline" onClick={() => setRejecting(false)}>Back</Button>
            <Button variant="destructive" onClick={() => reject.mutate()} isLoading={reject.isPending} disabled={!note.trim()}>
              Reject
            </Button>
          </>
        ) : (
          <>
            <Button variant="outline" onClick={onClose}>Close</Button>
            <Button variant="outline" onClick={() => setRejecting(true)} disabled={!plan}>Reject…</Button>
            <Button onClick={() => { setError(null); approve.mutate() }} isLoading={approve.isPending} disabled={blocked}>
              Approve and apply
            </Button>
          </>
        )}
      </div>
    </Modal>
  )
}
