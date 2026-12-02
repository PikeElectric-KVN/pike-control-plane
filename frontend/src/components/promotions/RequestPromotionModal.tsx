/**
 * Request a promotion to the next environment — of an app (with the data model
 * it binds to) or of the org's data model alone.
 *
 * Everything that would refuse the request is fetched up front (preflight) and
 * explained here, with a fix where there is one ("Publish vN+1 and request").
 * The bundles are frozen when the request is made: what the approver sees is
 * exactly what will land.
 */
import { useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowUpRight, Database } from 'lucide-react'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/input'
import { toast } from '@/components/ui/toaster'
import { apiError, promotionsApi, type PromotionKind } from '@/api/promotions'

/** Mount it only while open, so every opening starts from a clean form. */
export function RequestPromotionModal({
  open, onClose, kind, orgId, appId, appName,
}: {
  open: boolean
  onClose: () => void
  kind: PromotionKind
  orgId: string
  appId?: string
  appName?: string
}) {
  const qc = useQueryClient()
  const [target, setTarget] = useState('')
  const [refIds, setRefIds] = useState<Set<string>>(new Set())
  const [note, setNote] = useState('')
  const [error, setError] = useState<string | null>(null)

  // Default to the first target until one is picked.
  const { data: targets } = useQuery({
    queryKey: ['promotions', 'targets'],
    queryFn: () => promotionsApi.targets(),
    staleTime: 60_000,
  })
  const env = target || targets?.targets[0] || ''

  const { data: pre, isLoading, refetch } = useQuery({
    queryKey: ['promotion-preflight', kind, orgId, appId, env],
    queryFn: () => kind === 'app'
      ? promotionsApi.appPreflight(appId!, env || undefined)
      : promotionsApi.modelPreflight(orgId, env || undefined),
    enabled: open && !!targets && (kind === 'data_model' || !!appId),
  })

  const blockers = pre?.blockers ?? []
  const fixable = blockers.length > 0 && blockers.every((b) => b.fixable)
  const latest = pre?.app?.latest_version ?? 0
  const selectedRows = useMemo(
    () => (pre?.reference_tables ?? []).filter((t) => refIds.has(t.id)).reduce((n, t) => n + t.rows, 0),
    [pre?.reference_tables, refIds],
  )

  const submit = useMutation({
    mutationFn: (publishFirst: boolean) => kind === 'app'
      ? promotionsApi.requestApp(appId!, {
          target_env: env, reference_table_ids: [...refIds], note: note.trim() || undefined,
          publish_first: publishFirst,
        })
      : promotionsApi.requestModel(orgId, { target_env: env, reference_table_ids: [...refIds], note: note.trim() || undefined }),
    onSuccess: (req) => {
      qc.invalidateQueries({ queryKey: ['promotions'] })
      qc.invalidateQueries({ queryKey: ['versions'] })
      qc.invalidateQueries({ queryKey: ['diff'] })
      toast({
        title: `Requested promotion to ${req.target_env}`,
        description: `${req.app_name ? `${req.app_name} v${req.version_number}` : `Data model v${req.model_version}`} is waiting for ${req.target_env}'s super admin.`,
        variant: 'success',
      })
      onClose()
    },
    onError: (err) => { setError(apiError(err, 'The request failed.')); refetch() },
  })

  const toggle = (id: string) => setRefIds((s) => {
    const n = new Set(s)
    if (n.has(id)) n.delete(id); else n.add(id)
    return n
  })

  const title = kind === 'app' ? `Promote ${appName ?? 'app'}` : 'Promote data model'

  return (
    <Modal open={open} onClose={onClose} title={title} size="lg"
      description="Ask the next environment's super admin to take this. Nothing moves until they approve.">
      <div className="space-y-4">
        {isLoading && <p className="text-sm text-muted-foreground">Checking…</p>}

        {pre && pre.targets.length > 0 && (
          <div className="space-y-1">
            <label className="text-sm font-medium text-foreground">To</label>
            <select
              value={env}
              onChange={(e) => setTarget(e.target.value)}
              className="w-full h-9 px-2 text-sm bg-surface border border-border rounded-md text-foreground"
            >
              {pre.targets.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </div>
        )}

        {pre && (
          <div className="rounded-md border border-border bg-surface p-3 text-xs space-y-1">
            {kind === 'app' && (
              <p>App: <span className="text-foreground font-medium">{latest ? `v${latest}` : 'never published'}</span>
                {pre.app?.clean ? <span className="text-success"> · draft matches</span> : latest ? <span className="text-warning"> · draft has changes</span> : null}
              </p>
            )}
            <p>Data model: <span className="text-foreground font-medium">
              {pre.data_model.version_number ? `v${pre.data_model.version_number}` : 'not published'}
            </span>
              {pre.data_model.drifted && <span className="text-warning"> · tables changed since</span>}
            </p>
            <p className="text-muted-foreground">
              {kind === 'app'
                ? 'The app and every table and relationship travel. Existing workflows there keep their on/off state; new ones arrive off.'
                : 'Every table and relationship travels. Nothing already there is dropped.'}
            </p>
          </div>
        )}

        {(pre?.notices ?? []).map((n) => (
          <div key={n.code} className="rounded-md border border-info/30 bg-info/5 px-3 py-2 text-xs text-info">{n.message}</div>
        ))}

        {blockers.length > 0 && (
          <div className="space-y-1.5">
            {blockers.map((b) => (
              <div key={b.code} className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-warning">
                <AlertTriangle className="h-3.5 w-3.5 mt-0.5 shrink-0" />{b.message}
              </div>
            ))}
          </div>
        )}

        {pre && pre.reference_tables.length > 0 && (
          <div className="space-y-1.5">
            <p className="text-sm font-medium text-foreground flex items-center gap-1.5">
              <Database className="h-3.5 w-3.5" /> Reference data
            </p>
            <p className="text-[11px] text-muted-foreground">
              Tick the tables whose rows should travel too (lists, master data). Rows are added or updated by id there; nothing is deleted. Leave transactional tables unticked.
            </p>
            <div className="max-h-48 overflow-y-auto rounded-md border border-border divide-y divide-border">
              {pre.reference_tables.map((t) => (
                <label key={t.id} className="flex items-center gap-2 px-3 py-1.5 text-sm hover:bg-muted/40 cursor-pointer">
                  <input type="checkbox" checked={refIds.has(t.id)} onChange={() => toggle(t.id)} />
                  <span className="flex-1 truncate">{t.display_name || t.name}</span>
                  <span className="text-[11px] text-muted-foreground">{t.rows.toLocaleString()} rows</span>
                </label>
              ))}
            </div>
            {refIds.size > 0 && (
              <p className="text-[11px] text-muted-foreground">{refIds.size} table(s), {selectedRows.toLocaleString()} rows · limit {pre.max_bundle_mb} MB</p>
            )}
          </div>
        )}

        <Textarea label="Note for the approver (optional)" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="What's in this drop, anything to check after it lands" />

        {error && <p className="text-xs text-destructive">{error}</p>}

        <div className="flex justify-end gap-2 border-t border-border pt-4">
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          {kind === 'app' && fixable ? (
            <Button onClick={() => submit.mutate(true)} isLoading={submit.isPending} disabled={!env}>
              <ArrowUpRight className="h-4 w-4" /> Publish v{latest + 1} and request
            </Button>
          ) : (
            <Button onClick={() => submit.mutate(false)} isLoading={submit.isPending}
              disabled={!env || !pre || blockers.length > 0}>
              <ArrowUpRight className="h-4 w-4" /> Request promotion
            </Button>
          )}
        </div>
      </div>
    </Modal>
  )
}
