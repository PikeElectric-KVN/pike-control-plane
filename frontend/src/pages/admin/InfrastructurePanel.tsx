/**
 * Admin → Infrastructure: the data plane, as an operator sees it.
 *
 * Answers the questions that currently need psql and a DSN — which shards
 * exist, are they reachable, are their replicas caught up, how many orgs sit on
 * each, and how close is every Postgres server to its connection cap — and
 * exposes the two switches that are safe to flip from a web request.
 *
 * Deliberately not here: moving an org between shards. That is
 * `scripts/move_org.py`, a minutes-long dump/restore with a quiesce window.
 *
 * Health is live state, so this polls. The interval sits above the backend's
 * `REPLICA_HEALTH_TTL_SECONDS` probe cache, so polling never outruns the probe
 * and the extra requests cost a cache read rather than a round trip to every
 * standby.
 */
import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  Database,
  HardDrive,
  Server,
} from 'lucide-react'
import {
  shardsApi,
  type ConnectionBudget,
  type ReplicaHealth,
  type Shard,
  type ShardUpdate,
} from '@/api/shards'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { Input } from '@/components/ui/input'
import { toast } from '@/components/ui/toaster'
import { cn } from '@/utils/cn'

const POLL_MS = 15_000

/** Local to this panel: the codebase has no shared switch, and one control used
 *  in one place is not yet a component. */
function Toggle({
  checked,
  onChange,
  disabled,
  title,
  label,
  hint,
}: {
  checked: boolean
  onChange: (next: boolean) => void
  disabled?: boolean
  title?: string
  label: string
  hint?: string
}) {
  return (
    <div className="flex items-start justify-between gap-4 py-2">
      <div className="min-w-0">
        <p className={cn('text-sm font-medium', disabled ? 'text-muted-foreground' : 'text-foreground')}>
          {label}
        </p>
        {hint && <p className="text-xs text-muted-foreground mt-0.5">{hint}</p>}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        title={title}
        onClick={() => onChange(!checked)}
        className={cn(
          'relative mt-0.5 h-5 w-9 shrink-0 rounded-full transition-colors',
          'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring',
          'disabled:cursor-not-allowed disabled:opacity-50',
          checked ? 'bg-primary' : 'bg-muted',
        )}
      >
        <span
          className={cn(
            'absolute top-0.5 h-4 w-4 rounded-full bg-background shadow-sm transition-transform',
            checked ? 'translate-x-[1.125rem]' : 'translate-x-0.5',
          )}
        />
      </button>
    </div>
  )
}

function StatusDot({ ok, className }: { ok: boolean; className?: string }) {
  return (
    <span
      className={cn(
        'inline-block h-2 w-2 shrink-0 rounded-full',
        ok ? 'bg-success' : 'bg-destructive',
        className,
      )}
    />
  )
}

/** Null lag means the standby has replayed everything it was sent. That is zero
 *  lag, not unknown lag, and showing it as "—" would read as a broken probe. */
function formatLag(lag: number | null): string {
  if (lag === null) return 'caught up'
  if (lag < 1) return `${(lag * 1000).toFixed(0)}ms`
  return `${lag.toFixed(1)}s`
}

function ReplicaRow({ replica, threshold }: { replica: ReplicaHealth; threshold: number }) {
  // `usable` is the backend's answer, not ours — recomputing the lag comparison
  // here would let the screen and the router drift apart.
  const problem = !replica.reachable
    ? replica.error ?? 'unreachable'
    : !replica.in_recovery
      ? 'not a standby — this DSN points at a primary, reads are not routed here'
      : !replica.usable
        ? `lagging past the ${threshold}s threshold — reads fall back to the writer`
        : null

  return (
    <div className="flex items-start gap-2 py-1.5 text-sm">
      <StatusDot ok={replica.usable} className="mt-1.5" />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-mono text-xs text-foreground">{replica.server}</span>
          {replica.reachable && replica.in_recovery && (
            <span
              className={cn(
                'text-xs',
                replica.usable ? 'text-muted-foreground' : 'text-warning',
              )}
            >
              lag {formatLag(replica.lag_seconds)}
            </span>
          )}
        </div>
        {problem && <p className="text-xs text-warning mt-0.5">{problem}</p>}
      </div>
    </div>
  )
}

function ShardCard({
  shard,
  onUpdate,
  isSaving,
}: {
  shard: Shard
  onUpdate: (data: ShardUpdate) => void
  isSaving: boolean
}) {
  const [label, setLabel] = useState(shard.label)
  const [lag, setLag] = useState(
    shard.max_replica_lag_seconds === null ? '' : String(shard.max_replica_lag_seconds),
  )
  const hasReplica = shard.replicas.length > 0
  const { writer } = shard

  function commitLabel() {
    if (label !== shard.label) onUpdate({ label })
  }

  function commitLag() {
    const next = lag.trim() === '' ? null : Number(lag)
    if (next !== null && (!Number.isInteger(next) || next < 0)) {
      setLag(shard.max_replica_lag_seconds === null ? '' : String(shard.max_replica_lag_seconds))
      return
    }
    if (next !== shard.max_replica_lag_seconds) onUpdate({ max_replica_lag_seconds: next })
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-sm flex items-center gap-2">
            <Database className="h-4 w-4" />
            <span className="font-mono">{shard.id}</span>
          </CardTitle>
          <div className="flex flex-wrap items-center gap-1.5">
            {shard.is_default && <Badge variant="secondary">default</Badge>}
            {shard.is_control_db && <Badge variant="secondary">control db</Badge>}
            {!shard.is_registered && (
              <Badge variant="warning" title="Configured in DB_SHARD_DSNS but absent from the shards table — orgs.shard_id is a foreign key, so nothing can be placed here until the row exists.">
                no registry row
              </Badge>
            )}
            {!shard.is_configured && (
              <Badge variant="destructive" title="Registered but absent from DB_SHARD_DSNS in this deployment. Any org placed here fails on its first record request.">
                no DSN
              </Badge>
            )}
            {shard.moving_org_count > 0 && (
              <Badge variant="warning">{shard.moving_org_count} moving</Badge>
            )}
            <Badge variant="outline">
              {shard.org_count} {shard.org_count === 1 ? 'org' : 'orgs'}
            </Badge>
          </div>
        </div>
      </CardHeader>

      <CardContent className="space-y-4">
        <Input
          label="Label"
          placeholder="e.g. eu-west primary"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          onBlur={commitLabel}
          onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
          disabled={!shard.is_registered || isSaving}
        />

        {/* Writer */}
        <div>
          <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wide mb-1">
            Writer
          </p>
          <div className="flex items-start gap-2 text-sm">
            <StatusDot ok={writer.reachable && !writer.in_recovery} className="mt-1.5" />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="font-mono text-xs text-foreground">{writer.server}</span>
                {writer.latency_ms !== null && (
                  <span className="text-xs text-muted-foreground">
                    {writer.latency_ms.toFixed(0)}ms
                  </span>
                )}
                {writer.server_version && (
                  <span className="text-xs text-muted-foreground">{writer.server_version}</span>
                )}
              </div>
              {writer.in_recovery && (
                <p className="text-xs text-destructive mt-0.5">
                  in recovery — this server is a standby, so every write to the shard is failing
                </p>
              )}
              {writer.error && <p className="text-xs text-destructive mt-0.5">{writer.error}</p>}
            </div>
          </div>
        </div>

        {/* Replicas */}
        <div>
          <p className="text-xs font-semibold text-muted-foreground uppercase tracking-wide mb-1">
            Read replicas
          </p>
          {hasReplica ? (
            shard.replicas.map((r) => (
              <ReplicaRow key={r.server} replica={r} threshold={shard.effective_max_lag_seconds} />
            ))
          ) : (
            <p className="text-xs text-muted-foreground">
              None configured. Add one as{' '}
              <span className="font-mono">{shard.id}=&lt;dsn&gt;</span> in{' '}
              <span className="font-mono">DB_SHARD_REPLICA_DSNS</span> and redeploy — a DSN is a
              secret, not a database row.
            </p>
          )}
        </div>

        {/* Switches */}
        <div className="border-t border-border pt-1">
          <Toggle
            label="Accepting new orgs"
            hint="Placement only. Orgs already here keep resolving to this shard either way."
            checked={shard.is_accepting_new_orgs}
            disabled={!shard.is_registered || isSaving}
            onChange={(next) => onUpdate({ is_accepting_new_orgs: next })}
          />
          <Toggle
            label="Serve reads from replica"
            hint="Half of a two-part opt-in: the route must also ask for a replica. Only audit reads do today."
            checked={shard.reads_from_replica}
            disabled={!shard.is_registered || !hasReplica || isSaving}
            title={
              hasReplica
                ? undefined
                : 'No replica DSN is configured for this shard, so this switch would have no effect.'
            }
            onChange={(next) => onUpdate({ reads_from_replica: next })}
          />
          <div className="flex items-center justify-between gap-4 py-2">
            <div className="min-w-0">
              <p className="text-sm font-medium text-foreground">Max replication lag</p>
              <p className="text-xs text-muted-foreground mt-0.5">
                Past this, reads fall back to the writer. Blank inherits the deployment default
                ({shard.effective_max_lag_seconds}s).
              </p>
            </div>
            <div className="flex items-center gap-1.5 shrink-0">
              <Input
                type="number"
                min={0}
                step={1}
                className="w-20"
                placeholder={String(shard.effective_max_lag_seconds)}
                value={lag}
                onChange={(e) => setLag(e.target.value)}
                onBlur={commitLag}
                onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                disabled={!shard.is_registered || isSaving}
              />
              <span className="text-xs text-muted-foreground">s</span>
            </div>
          </div>
        </div>
      </CardContent>
    </Card>
  )
}

function BudgetCard({ budget }: { budget: ConnectionBudget }) {
  const capped = budget.max_user_connections > 0

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-sm flex items-center gap-2">
          <Server className="h-4 w-4" />
          Connection budget
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          Peak connections per Postgres server: (pool + overflow) × {budget.backend_max_replicas}{' '}
          backend replicas, summed over every pool that resolves to it.{' '}
          {capped ? (
            <>
              Cap is <span className="font-mono">{budget.max_user_connections}</span>.
            </>
          ) : (
            <>
              No cap declared — set <span className="font-mono">DB_MAX_USER_CONNECTIONS</span> to
              the tier&rsquo;s limit to turn the boot check on.
            </>
          )}
        </p>

        {budget.servers.map((s) => {
          const pct = capped
            ? Math.min(100, (s.peak_connections / budget.max_user_connections) * 100)
            : 0
          return (
            <div key={s.server} className="space-y-1">
              <div className="flex items-center justify-between gap-3 text-xs">
                <span className="font-mono text-foreground truncate">{s.server}</span>
                <span className={cn(s.over_cap ? 'text-destructive font-medium' : 'text-muted-foreground')}>
                  {s.peak_connections}
                  {capped && ` / ${budget.max_user_connections}`}
                </span>
              </div>
              {capped && (
                <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
                  <div
                    className={cn('h-full rounded-full', s.over_cap ? 'bg-destructive' : 'bg-primary')}
                    style={{ width: `${Math.max(pct, 2)}%` }}
                  />
                </div>
              )}
            </div>
          )
        })}

        {budget.servers.some((s) => s.over_cap) && (
          <div className="rounded-md bg-destructive/10 border border-destructive/30 p-3 flex gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-xs text-destructive">
              Over cap. The next boot will refuse to start. Lower{' '}
              <span className="font-mono">
                DB_POOL_SIZE/DB_MAX_OVERFLOW/DB_SHARD_POOL_SIZE/DB_SHARD_MAX_OVERFLOW/
                DB_REPLICA_POOL_SIZE/DB_REPLICA_MAX_OVERFLOW
              </span>{' '}
              or <span className="font-mono">BACKEND_MAX_REPLICAS</span>, or spread shards across
              more servers.
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  )
}

export function InfrastructurePanel() {
  const qc = useQueryClient()

  const { data: shards, isLoading, error } = useQuery({
    queryKey: ['admin-shards'],
    queryFn: () => shardsApi.list(),
    refetchInterval: POLL_MS,
  })

  const { data: budget } = useQuery({
    queryKey: ['admin-shard-budget'],
    queryFn: () => shardsApi.budget(),
    refetchInterval: POLL_MS,
  })

  const updateMutation = useMutation({
    mutationFn: ({ shardId, data }: { shardId: string; data: ShardUpdate }) =>
      shardsApi.update(shardId, data),
    onSuccess: (shard) => {
      qc.invalidateQueries({ queryKey: ['admin-shards'] })
      toast({ title: `Shard ${shard.id} updated`, variant: 'success' })
    },
    onError: (e: Error) => {
      // The client interceptor has already unwrapped the backend's reason onto
      // `message` — and the backend's refusals are the useful part here, e.g.
      // "this is the last shard accepting new orgs".
      toast({ title: 'Could not update shard', description: e.message, variant: 'destructive' })
      // Roll the optimistic-looking local inputs back to the server's truth.
      qc.invalidateQueries({ queryKey: ['admin-shards'] })
    },
  })

  if (isLoading) {
    return <p className="text-xs text-muted-foreground py-2">Loading…</p>
  }

  if (error) {
    return (
      <EmptyState
        icon={AlertTriangle}
        title="Could not load the data plane"
        description={(error as Error).message}
      />
    )
  }

  if (!shards || shards.length === 0) {
    return (
      <EmptyState
        icon={HardDrive}
        title="No shards"
        description="Neither the shards registry nor DB_SHARD_DSNS names a shard. The data plane cannot resolve any org."
      />
    )
  }

  const singleControlShard = shards.length === 1 && shards[0].is_control_db

  return (
    <div className="space-y-4">
      {singleControlShard && (
        <p className="text-xs text-muted-foreground">
          One shard, backed by the control database. Sharding is on; nothing has moved. Add{' '}
          <span className="font-mono">DB_SHARD_DSNS</span> to split the data plane onto its own
          server, then move orgs with{' '}
          <span className="font-mono">scripts/move_org.py</span>.
        </p>
      )}

      {shards.map((shard) => (
        <ShardCard
          // Remount on a server-side change so the label and lag inputs reset to
          // the values the backend just confirmed, rather than holding whatever
          // was typed into a refused edit.
          key={`${shard.id}:${shard.label}:${shard.max_replica_lag_seconds}`}
          shard={shard}
          isSaving={updateMutation.isPending}
          onUpdate={(data) => updateMutation.mutate({ shardId: shard.id, data })}
        />
      ))}

      {budget && <BudgetCard budget={budget} />}

      <p className="text-xs text-muted-foreground">
        Health describes the one backend replica that served this request — reachability and lag are
        facts about the Postgres server, so that is exact. A switch flipped here reaches the other
        backend replicas within their shard-policy cache TTL, not instantly.
      </p>
    </div>
  )
}
