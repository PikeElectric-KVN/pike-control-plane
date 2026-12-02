/**
 * Org → Shared data. Master data (e.g. Employees) owned and integrated once,
 * used read-only by other orgs.
 *
 *   Shared by us     — offer a table (columns, which rows), decide requests,
 *                      revoke, retire
 *   From other orgs  — what others offer, request it, our copies and their sync
 *
 * The providing org decides what leaves; inside the receiving org the copy is
 * an ordinary read-only table, so that org's app roles apply on top.
 */
import { useState } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus, RefreshCw, Share2, Download } from 'lucide-react'
import { PageHeader } from '@/components/ui/page-header'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { Card, CardContent } from '@/components/ui/card'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input, Textarea } from '@/components/ui/input'
import { Modal } from '@/components/ui/modal'
import { toast } from '@/components/ui/toaster'
import { formatDateTime } from '@/utils/formatters'
import { apiError } from '@/api/promotions'
import {
  sharesApi, type RowFilter, type ShareSubscription, type SubscriptionStatus, type TableShare,
} from '@/api/shares'
import { RowFilterEditor } from '@/components/sharing/RowFilterEditor'
import { syncedAgo } from '@/utils/syncedAgo'

const STATUS: Record<SubscriptionStatus, { label: string; variant: 'warning' | 'success' | 'destructive' | 'secondary' }> = {
  pending: { label: 'Waiting for approval', variant: 'warning' },
  active: { label: 'Active', variant: 'success' },
  rejected: { label: 'Rejected', variant: 'destructive' },
  revoked: { label: 'Revoked', variant: 'destructive' },
  ended: { label: 'Ended', variant: 'secondary' },
}

function StatusBadge({ status }: { status: SubscriptionStatus }) {
  const s = STATUS[status]
  return <Badge variant={s.variant}>{s.label}</Badge>
}

function describeFilter(f: RowFilter | null): string {
  if (!f?.conditions?.length) return 'all rows'
  return f.conditions.map((c) => `${c.field} ${c.op} ${Array.isArray(c.value) ? (c.value as unknown[]).join('/') : c.value ?? ''}`.trim())
    .join(f.logic === 'OR' ? ' or ' : ' and ')
}

export function SharedDataPage() {
  const { orgId } = useParams<{ orgId: string }>()
  return (
    <div>
      <PageHeader
        title="Shared data"
        description="Share master data like Employees with other organizations once, instead of integrating it in each. Copies are read-only and kept in sync."
      />
      <Tabs defaultValue="ours" className="max-w-5xl">
        <TabsList>
          <TabsTrigger value="ours">Shared by us</TabsTrigger>
          <TabsTrigger value="theirs">From other orgs</TabsTrigger>
        </TabsList>
        <TabsContent value="ours"><SharedByUs orgId={orgId!} /></TabsContent>
        <TabsContent value="theirs"><FromOthers orgId={orgId!} /></TabsContent>
      </Tabs>
    </div>
  )
}

// ── Shared by us ──────────────────────────────────────────────────────────────

function SharedByUs({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const [publishing, setPublishing] = useState(false)
  const [approving, setApproving] = useState<{ sub: ShareSubscription; share: TableShare } | null>(null)
  const { data: shares = [], error } = useQuery({ queryKey: ['shares', orgId], queryFn: () => sharesApi.list(orgId) })
  const refresh = () => qc.invalidateQueries({ queryKey: ['shares', orgId] })
  const fail = (title: string) => (err: unknown) => toast({ title, description: apiError(err, ''), variant: 'destructive' })

  const reject = useMutation({
    mutationFn: ({ id, note }: { id: string; note: string }) => sharesApi.reject(id, note),
    onSuccess: refresh, onError: fail('Could not reject'),
  })
  const revoke = useMutation({
    mutationFn: (id: string) => sharesApi.revoke(id),
    onSuccess: refresh, onError: fail('Could not revoke'),
  })
  const retire = useMutation({
    mutationFn: (id: string) => sharesApi.retire(id),
    onSuccess: refresh, onError: fail('Could not retire'),
  })

  if (error) return <p className="text-sm text-muted-foreground">{apiError(error, 'Only org owners and admins manage shared data.')}</p>

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button size="sm" onClick={() => setPublishing(true)}><Plus className="h-4 w-4" />Share a table</Button>
      </div>
      {shares.length === 0 && (
        <p className="text-sm text-muted-foreground">Nothing shared yet. Share a table to let other organizations use a read-only copy of it.</p>
      )}
      {shares.map((s) => (
        <Card key={s.id}>
          <CardContent className="py-4 space-y-3">
            <div className="flex items-start gap-3">
              <div className="flex-1 min-w-0">
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="font-medium">{s.name}</span>
                  <span className="text-xs text-muted-foreground">from table {s.table_name}</span>
                  {s.status === 'retired' && <Badge variant="secondary">Retired</Badge>}
                  {!s.listed && s.status === 'active' && <Badge variant="outline">Unlisted</Badge>}
                </div>
                <p className="text-xs text-muted-foreground mt-0.5">
                  Columns: {s.fields.map((f) => f.label || f.name).join(', ')} · Rows: {describeFilter(s.default_row_filter)}
                </p>
                {s.description && <p className="text-xs text-foreground/80 mt-0.5">{s.description}</p>}
              </div>
              {s.status === 'active' && (
                <Button size="sm" variant="ghost" onClick={() => {
                  if (confirm(`Retire '${s.name}'? Every organization's copy is emptied.`)) retire.mutate(s.id)
                }}>Retire</Button>
              )}
            </div>
            {(s.subscriptions?.length ?? 0) > 0 && (
              <div className="divide-y divide-border rounded-md border border-border">
                {s.subscriptions!.map((sub) => (
                  <div key={sub.id} className="px-3 py-2 flex items-center gap-3 text-sm">
                    <div className="flex-1 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-medium">{sub.subscriber_org_name}</span>
                        <StatusBadge status={sub.status} />
                        {sub.status === 'active' && <span className="text-[11px] text-muted-foreground">{sub.row_count} rows · {syncedAgo(sub.last_synced_at)}</span>}
                      </div>
                      <p className="text-[11px] text-muted-foreground">
                        {sub.requested_by}{sub.note ? ` — “${sub.note}”` : ''}
                        {sub.status !== 'pending' && sub.row_filter ? ` · rows: ${describeFilter(sub.row_filter)}` : ''}
                        {sub.decision_note ? ` · ${sub.decision_note}` : ''}
                      </p>
                      {sub.last_error && <p className="text-[11px] text-warning">{sub.last_error}</p>}
                    </div>
                    {sub.status === 'pending' && (
                      <>
                        <Button size="sm" onClick={() => setApproving({ sub, share: s })}>Review</Button>
                        <Button size="sm" variant="ghost" onClick={() => {
                          const note = prompt('Why? The requester sees this.')
                          if (note?.trim()) reject.mutate({ id: sub.id, note })
                        }}>Reject</Button>
                      </>
                    )}
                    {sub.status === 'active' && (
                      <Button size="sm" variant="ghost" onClick={() => {
                        if (confirm(`Revoke ${sub.subscriber_org_name}'s access? Their copy is emptied.`)) revoke.mutate(sub.id)
                      }}>Revoke</Button>
                    )}
                  </div>
                ))}
              </div>
            )}
          </CardContent>
        </Card>
      ))}
      {publishing && <PublishModal orgId={orgId} onClose={() => setPublishing(false)} onDone={refresh} />}
      {approving && <ApproveModal key={approving.sub.id} {...approving} onClose={() => setApproving(null)} onDone={refresh} />}
    </div>
  )
}

function PublishModal({ orgId, onClose, onDone }: { orgId: string; onClose: () => void; onDone: () => void }) {
  const [tableId, setTableId] = useState('')
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [filter, setFilter] = useState<RowFilter | null>(null)
  const [listed, setListed] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const { data: tables = [] } = useQuery({ queryKey: ['shareable-tables', orgId], queryFn: () => sharesApi.shareableTables(orgId) })
  const table = tables.find((t) => t.id === tableId)

  const publish = useMutation({
    mutationFn: () => sharesApi.publish(orgId, {
      table_id: tableId, name: name.trim() || table?.name || '', description: description.trim() || undefined,
      field_ids: [...picked], row_filter: filter, listed,
    }),
    onSuccess: (s) => { toast({ title: `Shared '${s.name}'`, variant: 'success' }); onDone(); onClose() },
    onError: (err) => setError(apiError(err, 'Could not share the table.')),
  })

  return (
    <Modal open onClose={onClose} title="Share a table" size="lg"
      description="Other organizations request it; you approve each one. They get a read-only copy kept in sync.">
      <div className="space-y-4 max-h-[65vh] overflow-y-auto pr-1">
        <div className="space-y-1">
          <label className="text-sm font-medium">Table</label>
          <select value={tableId} onChange={(e) => {
            const t = tables.find((x) => x.id === e.target.value)
            setTableId(e.target.value); setPicked(new Set(t?.fields.map((f) => f.id) ?? [])); setFilter(null)
            if (!name.trim()) setName(t?.display_name || t?.name || '')
          }} className="w-full h-9 px-2 text-sm bg-surface border border-border rounded-md">
            <option value="">— choose —</option>
            {tables.map((t) => <option key={t.id} value={t.id}>{t.display_name || t.name}</option>)}
          </select>
        </div>
        {table && (
          <>
            <Input label="Name others see" value={name} onChange={(e) => setName(e.target.value)} />
            <Textarea label="Description (optional)" value={description} onChange={(e) => setDescription(e.target.value)}
              placeholder="What it holds, where it comes from, how fresh it is" />
            <div className="space-y-1">
              <p className="text-sm font-medium">Columns that leave this organization</p>
              <p className="text-[11px] text-muted-foreground">Untick anything sensitive (salary, SSN…). Record ids and created/updated dates always travel.</p>
              <div className="grid grid-cols-2 gap-1 rounded-md border border-border p-2 max-h-48 overflow-y-auto">
                {table.fields.map((f) => (
                  <label key={f.id} className="flex items-center gap-2 text-sm">
                    <input type="checkbox" checked={picked.has(f.id)} onChange={() => setPicked((s) => {
                      const n = new Set(s); if (n.has(f.id)) n.delete(f.id); else n.add(f.id); return n
                    })} />
                    <span className="truncate">{f.label || f.name}</span>
                    <span className="text-[10px] text-muted-foreground">{f.field_type}</span>
                  </label>
                ))}
              </div>
            </div>
            <div className="space-y-1">
              <p className="text-sm font-medium">Rows (default for every request — you can narrow it per organization when approving)</p>
              <RowFilterEditor columns={table.fields} value={filter} onChange={setFilter} />
            </div>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={listed} onChange={(e) => setListed(e.target.checked)} />
              Listed — every organization here can see this offer and request it
            </label>
          </>
        )}
        {error && <p className="text-xs text-destructive">{error}</p>}
      </div>
      <div className="flex justify-end gap-2 border-t border-border pt-4 mt-4">
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button onClick={() => publish.mutate()} isLoading={publish.isPending} disabled={!table || picked.size === 0}>
          <Share2 className="h-4 w-4" />Share
        </Button>
      </div>
    </Modal>
  )
}

function ApproveModal({ sub, share, onClose, onDone }: { sub: ShareSubscription; share: TableShare; onClose: () => void; onDone: () => void }) {
  const [filter, setFilter] = useState<RowFilter | null>(share.default_row_filter)
  const [error, setError] = useState<string | null>(null)
  const approve = useMutation({
    mutationFn: () => sharesApi.approve(sub.id, filter),
    onSuccess: (s) => {
      toast({ title: `Approved ${s.subscriber_org_name}`, description: `${s.row_count} rows copied.`, variant: 'success' })
      onDone(); onClose()
    },
    onError: (err) => setError(apiError(err, 'Approving failed.')),
  })
  return (
    <Modal open onClose={onClose} title={`Share '${share.name}' with ${sub.subscriber_org_name}?`} size="lg"
      description={`${sub.requested_by} asked${sub.note ? `: “${sub.note}”` : '.'}`}>
      <div className="space-y-3">
        <p className="text-sm">They receive: <b>{share.fields.map((f) => f.label || f.name).join(', ')}</b>, read-only, kept in sync.</p>
        <div className="space-y-1">
          <p className="text-sm font-medium">Rows {sub.subscriber_org_name} receives</p>
          <RowFilterEditor columns={share.fields} value={filter} onChange={setFilter} />
        </div>
        <p className="text-[11px] text-muted-foreground">Their own app roles can narrow this further inside their organization; they can never see more.</p>
        {error && <p className="text-xs text-destructive">{error}</p>}
      </div>
      <div className="flex justify-end gap-2 border-t border-border pt-4 mt-4">
        <Button variant="outline" onClick={onClose}>Cancel</Button>
        <Button onClick={() => approve.mutate()} isLoading={approve.isPending}>Approve</Button>
      </div>
    </Modal>
  )
}

// ── From other orgs ───────────────────────────────────────────────────────────

function FromOthers({ orgId }: { orgId: string }) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { data: catalog = [], error } = useQuery({ queryKey: ['share-catalog', orgId], queryFn: () => sharesApi.catalog(orgId) })
  const { data: subs = [] } = useQuery({ queryKey: ['share-subs', orgId], queryFn: () => sharesApi.subscriptions(orgId) })
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ['share-catalog', orgId] })
    qc.invalidateQueries({ queryKey: ['share-subs', orgId] })
    qc.invalidateQueries({ queryKey: ['tables', orgId] })
  }
  const fail = (title: string) => (err: unknown) => toast({ title, description: apiError(err, ''), variant: 'destructive' })
  const request = useMutation({
    mutationFn: ({ id, note }: { id: string; note?: string }) => sharesApi.request(orgId, id, note),
    onSuccess: () => { toast({ title: 'Requested', description: 'The sharing organization will review it.' }); refresh() },
    onError: fail('Could not request'),
  })
  const resync = useMutation({ mutationFn: sharesApi.resync, onSuccess: refresh, onError: fail('Resync failed') })
  const unsubscribe = useMutation({ mutationFn: sharesApi.unsubscribe, onSuccess: refresh, onError: fail('Could not unsubscribe') })

  if (error) return <p className="text-sm text-muted-foreground">{apiError(error, 'Only org owners and admins manage shared data.')}</p>

  const mine = subs.filter((s) => s.status === 'active' || s.status === 'pending')

  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <h3 className="text-sm font-semibold">Our copies</h3>
        {mine.length === 0 ? <p className="text-xs text-muted-foreground">None yet.</p> : (
          <div className="divide-y divide-border rounded-md border border-border">
            {mine.map((s) => (
              <div key={s.id} className="px-3 py-2 flex items-center gap-3 text-sm">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium">{s.share_name}</span>
                    <span className="text-xs text-muted-foreground">from {s.provider_org_name}</span>
                    <StatusBadge status={s.status} />
                  </div>
                  <p className="text-[11px] text-muted-foreground">
                    {s.status === 'active' ? `${s.row_count} rows · ${syncedAgo(s.last_synced_at)} · table ${s.replica_table_name}` : `requested ${s.created_at ? formatDateTime(s.created_at) : ''}`}
                  </p>
                  {s.last_error && <p className="text-[11px] text-warning">{s.last_error}</p>}
                </div>
                {s.status === 'active' && s.replica_table_id && (
                  <>
                    <Button size="sm" variant="ghost" onClick={() => navigate(`/orgs/${orgId}/tables/${s.replica_table_id}`)}>Open</Button>
                    <Button size="sm" variant="ghost" onClick={() => resync.mutate(s.id)} isLoading={resync.isPending && resync.variables === s.id}>
                      <RefreshCw className="h-3.5 w-3.5" />Resync
                    </Button>
                  </>
                )}
                <Button size="sm" variant="ghost" onClick={() => {
                  if (confirm(s.status === 'active' ? `Unsubscribe from '${s.share_name}'? The copy's rows are removed.` : 'Cancel this request?')) unsubscribe.mutate(s.id)
                }}>{s.status === 'active' ? 'Unsubscribe' : 'Cancel'}</Button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="space-y-2">
        <h3 className="text-sm font-semibold">Available</h3>
        {catalog.length === 0 && <p className="text-xs text-muted-foreground">No other organization shares a table yet.</p>}
        {catalog.map((s) => {
          const my = s.my_subscription
          const open = my && (my.status === 'active' || my.status === 'pending')
          return (
            <Card key={s.id}>
              <CardContent className="py-3 flex items-start gap-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium">{s.name}</span>
                    <span className="text-xs text-muted-foreground">shared by {s.provider_org_name}</span>
                    {my && <StatusBadge status={my.status} />}
                  </div>
                  {s.description && <p className="text-xs text-foreground/80 mt-0.5">{s.description}</p>}
                  <p className="text-[11px] text-muted-foreground mt-0.5">Columns: {s.fields.map((f) => f.label || f.name).join(', ')}</p>
                  {my?.status === 'rejected' && my.decision_note && <p className="text-[11px] text-destructive">Rejected: {my.decision_note}</p>}
                </div>
                {!open && (
                  <Button size="sm" onClick={() => {
                    const note = prompt(`Request '${s.name}' from ${s.provider_org_name}. Note for them (optional):`)
                    if (note !== null) request.mutate({ id: s.id, note: note || undefined })
                  }}><Download className="h-4 w-4" />Request</Button>
                )}
              </CardContent>
            </Card>
          )
        })}
      </div>
    </div>
  )
}
