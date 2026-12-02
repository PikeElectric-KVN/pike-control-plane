/**
 * Admin → Promotions. Both halves of an environment hop, because a middle
 * environment (QA, UAT) is the target of the one below and the source of the
 * one above:
 *
 *   Inbox             — requests the upstream offers this environment; review → approve / reject
 *   Upstream          — the environment this one pulls from (its URL + the key it issued)
 *   Downstream keys   — keys this environment issues to the one above (shown once)
 *   History           — every decision taken here
 *
 * Setup per hop, e.g. Dev → QA: Dev issues a key for "QA" here; QA's super
 * admin pastes it under Upstream with Dev's URL and tests the connection.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDownToLine, Copy, Inbox, KeyRound, RefreshCw, History } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { toast } from '@/components/ui/toaster'
import { formatDateTime } from '@/utils/formatters'
import { PromotionReviewDrawer } from '@/components/promotions/PromotionReviewDrawer'
import { PromotionStatusBadge } from '@/components/promotions/PromotionHistory'
import { apiError, promotionAdminApi, type PeerLink } from '@/api/promotions'

const LOG_STATUS: Record<string, 'success' | 'destructive' | 'info' | 'secondary'> = {
  applied: 'success', failed: 'destructive', applying: 'info', rejected: 'secondary',
}

export function PromotionsPanel() {
  const qc = useQueryClient()
  const [reviewing, setReviewing] = useState<string | null>(null)
  const [newKey, setNewKey] = useState<PeerLink | null>(null)
  const [linkEnv, setLinkEnv] = useState('')
  const [up, setUp] = useState<{ name: string; base_url: string; key: string } | null>(null)

  const { data: upstreamInfo } = useQuery({ queryKey: ['promotion-upstream'], queryFn: promotionAdminApi.getUpstream })
  const upstream = upstreamInfo?.upstream ?? null
  const envName = upstreamInfo?.environment_name

  const { data: inbox, isFetching: inboxLoading, refetch: refetchInbox } = useQuery({
    queryKey: ['promotion-inbox'], queryFn: promotionAdminApi.inbox, enabled: !!upstream,
  })
  const { data: links = [] } = useQuery({ queryKey: ['peer-links'], queryFn: promotionAdminApi.listLinks })
  const { data: history = [] } = useQuery({ queryKey: ['promotion-history'], queryFn: promotionAdminApi.history })

  const onKey = (link: PeerLink) => { setNewKey(link); qc.invalidateQueries({ queryKey: ['peer-links'] }) }
  const fail = (title: string) => (err: unknown) => toast({ title, description: apiError(err, ''), variant: 'destructive' })

  const createLink = useMutation({ mutationFn: () => promotionAdminApi.createLink(linkEnv.trim()), onSuccess: (l) => { setLinkEnv(''); onKey(l) }, onError: fail('Could not issue the key') })
  const rotateLink = useMutation({ mutationFn: promotionAdminApi.rotateLink, onSuccess: onKey, onError: fail('Could not rotate the key') })
  const revokeLink = useMutation({ mutationFn: promotionAdminApi.revokeLink, onSuccess: () => qc.invalidateQueries({ queryKey: ['peer-links'] }), onError: fail('Could not revoke the key') })

  const saveUpstream = useMutation({
    mutationFn: () => promotionAdminApi.setUpstream({ name: up!.name.trim(), base_url: up!.base_url.trim(), key: up!.key.trim() || undefined }),
    onSuccess: () => { setUp(null); qc.invalidateQueries({ queryKey: ['promotion-upstream'] }); qc.invalidateQueries({ queryKey: ['promotion-inbox'] }) },
    onError: fail('Could not save the upstream'),
  })
  const testUpstream = useMutation({
    mutationFn: promotionAdminApi.testUpstream,
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ['promotion-upstream'] })
      toast({ title: 'Connected', description: `${upstream?.name} (${r.meta.environment_name ?? 'unnamed'}) accepts this environment as "${r.meta.link.target_env}".`, variant: 'success' })
    },
    onError: (err) => { qc.invalidateQueries({ queryKey: ['promotion-upstream'] }); fail('Connection failed')(err) },
  })
  const removeUpstream = useMutation({
    mutationFn: promotionAdminApi.deleteUpstream,
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['promotion-upstream'] }) },
  })
  const retry = useMutation({
    mutationFn: promotionAdminApi.retryReport,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['promotion-history'] }),
    onError: fail('Still could not reach the upstream'),
  })

  const liveLinks = links.filter((l) => !l.revoked_at)

  const { data: settings } = useQuery({ queryKey: ['promotion-settings'], queryFn: promotionAdminApi.getSettings })
  const setSettings = useMutation({
    mutationFn: promotionAdminApi.setSettings,
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['promotion-settings'] }); qc.invalidateQueries({ queryKey: ['meta'] }) },
    onError: fail('Could not change the setting'),
  })

  return (
    <div className="space-y-6">
      {!envName && (
        <div className="rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-warning">
          This environment has no <code>ENVIRONMENT_NAME</code>. It can issue keys, but cannot pull from an upstream until it has one.
        </div>
      )}

      {/* Publishing in this environment */}
      <Card>
        <CardContent className="py-4">
          <label className="flex items-start gap-3 cursor-pointer">
            <input type="checkbox" className="mt-1" checked={!!settings?.publish_via_promotion_only}
              disabled={!settings || setSettings.isPending}
              onChange={(e) => setSettings.mutate({ publish_via_promotion_only: e.target.checked })} />
            <span>
              <span className="text-sm font-medium">New versions arrive only by promotion</span>
              <span className="block text-xs text-muted-foreground">
                Turn on in QA, UAT and Prod. Publishing, reverting and importing apps or data models by hand are switched
                off here, so v3 means exactly the same thing in every environment. Builders can still edit and test drafts.
              </span>
              {settings?.updated_by && (
                <span className="block text-[11px] text-muted-foreground mt-0.5">
                  Last changed by {settings.updated_by}{settings.updated_at ? ` · ${formatDateTime(settings.updated_at)}` : ''}
                </span>
              )}
            </span>
          </label>
        </CardContent>
      </Card>

      {/* Inbox */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="text-sm flex items-center gap-2"><Inbox className="h-4 w-4" />Inbox{upstream ? ` — from ${upstream.name}` : ''}</CardTitle>
          {upstream && (
            <Button size="sm" variant="ghost" onClick={() => refetchInbox()} isLoading={inboxLoading}>
              <RefreshCw className="h-3.5 w-3.5" />Refresh
            </Button>
          )}
        </CardHeader>
        <CardContent>
          {!upstream ? (
            <p className="text-xs text-muted-foreground">Set up the upstream below to see what it offers this environment.</p>
          ) : inbox?.error ? (
            <p className="text-xs text-destructive">{inbox.error}</p>
          ) : (inbox?.requests.length ?? 0) === 0 ? (
            <p className="text-xs text-muted-foreground">Nothing waiting.</p>
          ) : (
            <div className="divide-y divide-border rounded-md border border-border">
              {inbox!.requests.map((r) => (
                <div key={r.id} className="px-3 py-2 flex items-center gap-3">
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2 text-sm flex-wrap">
                      <span className="font-medium">{r.kind === 'app' ? `${r.app_name} v${r.version_number}` : `Data model v${r.model_version}`}</span>
                      <Badge variant="outline">{r.kind === 'app' ? 'App' : 'Data model'}</Badge>
                      <PromotionStatusBadge status={r.status} />
                      {r.local && <Badge variant={LOG_STATUS[r.local.status] ?? 'secondary'}>here: {r.local.status}</Badge>}
                    </div>
                    <p className="text-[11px] text-muted-foreground">
                      {r.org_name} · {r.requester_email} · {r.created_at ? formatDateTime(r.created_at) : ''}
                      {r.note ? ` · “${r.note}”` : ''}
                    </p>
                  </div>
                  <Button size="sm" onClick={() => setReviewing(r.id)}>Review</Button>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* Upstream */}
      <Card>
        <CardHeader className="flex flex-row items-center justify-between">
          <CardTitle className="text-sm flex items-center gap-2"><ArrowDownToLine className="h-4 w-4" />Upstream</CardTitle>
          {upstream && !up && (
            <div className="flex gap-2">
              <Button size="sm" variant="outline" onClick={() => testUpstream.mutate()} isLoading={testUpstream.isPending}>Test connection</Button>
              <Button size="sm" variant="ghost" onClick={() => setUp({ name: upstream.name, base_url: upstream.base_url, key: '' })}>Edit</Button>
              <Button size="sm" variant="ghost" onClick={() => removeUpstream.mutate()}>Remove</Button>
            </div>
          )}
        </CardHeader>
        <CardContent className="space-y-3">
          {up ? (
            <div className="space-y-3">
              <Input label="Name" placeholder="Dev" value={up.name} onChange={(e) => setUp({ ...up, name: e.target.value })} />
              <Input label="Backend URL" placeholder="https://kbase-dev-backend.….azurecontainerapps.io" value={up.base_url}
                onChange={(e) => setUp({ ...up, base_url: e.target.value })}
                hint="The upstream's API (backend) address, not the web app's — in Azure it's the container app ending in '-backend'." />
              <Input label={upstream ? 'Key (leave blank to keep the current one)' : 'Key'} placeholder="pk_pl_…" type="password"
                value={up.key} onChange={(e) => setUp({ ...up, key: e.target.value })}
                hint={`Issued by the upstream's super admin for "${envName ?? 'this environment'}". Stored encrypted.`} />
              <div className="flex justify-end gap-2">
                <Button variant="outline" onClick={() => setUp(null)}>Cancel</Button>
                <Button onClick={() => saveUpstream.mutate()} isLoading={saveUpstream.isPending}
                  disabled={!up.name.trim() || !up.base_url.trim() || (!upstream && !up.key.trim())}>Save</Button>
              </div>
            </div>
          ) : upstream ? (
            <div className="text-sm space-y-1">
              <p><b>{upstream.name}</b> · <span className="text-muted-foreground">{upstream.base_url}</span> · <code className="text-xs">{upstream.key_prefix}</code></p>
              {upstream.last_error
                ? <p className="text-xs text-destructive">{upstream.last_error}</p>
                : upstream.last_checked_at && <p className="text-xs text-success">Connected{upstream.upstream_env ? ` to ${upstream.upstream_env}` : ''} · checked {formatDateTime(upstream.last_checked_at)}</p>}
            </div>
          ) : (
            <div className="flex items-center justify-between gap-4">
              <p className="text-xs text-muted-foreground">The environment this one takes promotions from (e.g. Dev for QA). Its super admin issues a key for this environment.</p>
              <Button size="sm" onClick={() => setUp({ name: '', base_url: '', key: '' })}>Set up</Button>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Downstream keys */}
      <Card>
        <CardHeader>
          <CardTitle className="text-sm flex items-center gap-2"><KeyRound className="h-4 w-4" />Downstream keys</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-muted-foreground">
            A read-only key for the environment above this one (e.g. QA, when this is Dev). It can only read the promotion requests addressed to that environment and report its decisions — nothing else.
          </p>
          <div className="flex gap-2">
            <Input placeholder="Environment name, e.g. QA" value={linkEnv} onChange={(e) => setLinkEnv(e.target.value)} />
            <Button onClick={() => createLink.mutate()} isLoading={createLink.isPending} disabled={!linkEnv.trim()}>Issue key</Button>
          </div>
          {liveLinks.length > 0 && (
            <div className="divide-y divide-border rounded-md border border-border">
              {liveLinks.map((l) => (
                <div key={l.id} className="px-3 py-2 flex items-center gap-3 text-sm">
                  <span className="font-medium">{l.target_env}</span>
                  <code className="text-xs text-muted-foreground">{l.key_prefix}</code>
                  <span className="flex-1 text-[11px] text-muted-foreground">
                    {l.last_used_at ? `last used ${formatDateTime(l.last_used_at)}` : 'never used'}
                  </span>
                  <Button size="sm" variant="ghost" onClick={() => rotateLink.mutate(l.id)}>Rotate</Button>
                  <Button size="sm" variant="ghost" onClick={() => revokeLink.mutate(l.id)}>Revoke</Button>
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {/* History */}
      <Card>
        <CardHeader>
          <CardTitle className="text-sm flex items-center gap-2"><History className="h-4 w-4" />History</CardTitle>
        </CardHeader>
        <CardContent>
          {history.length === 0 ? (
            <p className="text-xs text-muted-foreground">No decisions yet.</p>
          ) : (
            <div className="divide-y divide-border rounded-md border border-border">
              {history.map((h) => (
                <div key={h.id} className="px-3 py-2 flex items-start gap-3">
                  <div className="flex-1 min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2 text-sm flex-wrap">
                      <span className="font-medium">{h.kind === 'app' ? `${h.app_name} v${h.version_number}` : `Data model v${h.model_version}`}</span>
                      <Badge variant={LOG_STATUS[h.status] ?? 'secondary'}>{h.status}</Badge>
                      {h.mode && <span className="text-[11px] text-muted-foreground">{h.mode}</span>}
                      <span className="text-[11px] text-muted-foreground">from {h.upstream_name}</span>
                    </div>
                    <p className="text-[11px] text-muted-foreground">
                      {h.decided_by_email} · {h.created_at ? formatDateTime(h.created_at) : ''}
                      {h.decision_note ? ` · “${h.decision_note}”` : ''}
                    </p>
                    {h.error && <p className="text-[11px] text-destructive">{h.error}</p>}
                    {h.report_status === 'failed' && (
                      <p className="text-[11px] text-warning">Not yet reported to {h.upstream_name}: {h.report_error}</p>
                    )}
                  </div>
                  {h.report_status === 'failed' && (
                    <Button size="sm" variant="ghost" onClick={() => retry.mutate(h.id)} isLoading={retry.isPending && retry.variables === h.id}>Retry report</Button>
                  )}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <PromotionReviewDrawer key={reviewing ?? 'none'} requestId={reviewing} onClose={() => setReviewing(null)} />

      <Modal open={!!newKey} onClose={() => setNewKey(null)} title={`Key for ${newKey?.target_env ?? ''}`} size="md"
        description="Copy it now — it is not shown again. Only its fingerprint is kept here.">
        <div className="space-y-3">
          <div className="flex items-center gap-2">
            <code className="flex-1 break-all rounded-md border border-border bg-surface px-3 py-2 text-xs">{newKey?.key}</code>
            <Button size="icon" variant="outline" title="Copy"
              onClick={() => { navigator.clipboard?.writeText(newKey?.key ?? ''); toast({ title: 'Copied' }) }}>
              <Copy className="h-4 w-4" />
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            In {newKey?.target_env}: Admin → Promotions → Upstream → paste this key with this environment's backend URL, then Test connection.
          </p>
          <div className="flex justify-end"><Button onClick={() => setNewKey(null)}>Done</Button></div>
        </div>
      </Modal>
    </div>
  )
}
