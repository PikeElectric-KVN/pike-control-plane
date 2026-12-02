import { useState, useEffect } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import {
  CheckCircle2, XCircle, Clock, ChevronRight, ChevronDown,
  Search, RefreshCw, AlertCircle, Loader2, Trash2,
} from 'lucide-react'
import { workflowsApi } from '@/api/workflows'
import { Input } from '@/components/ui/input'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { CompactJsonView } from '@/components/CompactJsonView'
import { cn } from '@/utils/cn'
import type { WorkflowRun, WorkflowStepRun } from '@/api/workflows'

const ACTION_LABELS: Record<string, string> = {
  send_email:        'Send Email',
  send_notification: 'Send Notification',
  webhook:           'Call Webhook',
  create_record:     'Create Record',
  update_record:     'Update Record',
  delete_record:     'Delete Record',
  python:            'Run Python',
  approval:          'Approval',
  if_condition:      'If Condition',
  if_else:           'If / Else',
  switch:            'Switch',
  loop:              'Loop',
}

function fmtAction(action_type: string): string {
  return ACTION_LABELS[action_type] ?? action_type.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

const STATUS_ICON: Record<string, React.ReactNode> = {
  success:          <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />,
  failed:           <XCircle className="h-4 w-4 text-destructive shrink-0" />,
  partial:          <AlertCircle className="h-4 w-4 text-amber-400 shrink-0" />,
  pending_approval: <Clock className="h-4 w-4 text-amber-400 shrink-0" />,
  stopped:          <XCircle className="h-4 w-4 text-muted-foreground shrink-0" />,
}

const STATUS_BADGE: Record<string, 'success' | 'destructive' | 'warning' | 'secondary'> = {
  success:          'success',
  failed:           'destructive',
  partial:          'warning',
  pending_approval: 'warning',
  stopped:          'secondary',
}

export interface WorkflowRunWithName extends WorkflowRun {
  workflow_name: string
}

function StepTrace({ runId }: { runId: string }) {
  const { data: steps = [], isLoading } = useQuery<WorkflowStepRun[]>({
    queryKey: ['workflow-run-steps', runId],
    queryFn: () => workflowsApi.getRunStepResults(runId),
  })

  if (isLoading) {
    return <div className="px-4 py-3 text-xs text-muted-foreground animate-pulse">Loading steps…</div>
  }
  if (steps.length === 0) {
    return <div className="px-4 py-3 text-xs text-muted-foreground">No step details recorded.</div>
  }

  return (
    <div className="px-4 pb-3 space-y-2 bg-background/40 border-t border-border">
      {steps.map((step, i) => (
        <div key={step.id} className="rounded-lg border border-border bg-card p-2.5 text-xs">
          <div className="flex items-center gap-2 mb-1">
            {STATUS_ICON[step.status] ?? <Clock className="h-3.5 w-3.5 text-muted-foreground shrink-0" />}
            <span className="text-muted-foreground text-[10px] shrink-0">#{step.step_order + 1}</span>
            <span className="font-medium text-foreground">{step.step_label || (step.action_type ? fmtAction(step.action_type) : `Step ${i + 1}`)}</span>
            <span className="ml-auto text-muted-foreground flex items-center gap-1.5">
              {step.started_at && new Date(step.started_at).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })}
              {step.duration_ms != null && <span>· {step.duration_ms}ms</span>}
            </span>
            <Badge variant={STATUS_BADGE[step.status] ?? 'secondary'} className="text-[10px] px-1.5 py-0">
              {step.status}
            </Badge>
          </div>

          {step.error && (
            <pre className="mt-1.5 rounded bg-destructive/10 border border-destructive/20 px-2 py-1.5 text-destructive overflow-x-auto whitespace-pre-wrap break-all">
              {step.error}
            </pre>
          )}
          {step.logs && (
            <pre className="mt-1.5 rounded bg-black/20 px-2 py-1.5 text-muted-foreground overflow-x-auto whitespace-pre-wrap break-all font-mono">
              {step.logs}
            </pre>
          )}
          {step.output && Object.keys(step.output).length > 0 && (
            <details className="mt-1.5">
              <summary className="cursor-pointer text-muted-foreground hover:text-foreground select-none">Output</summary>
              <div className="mt-1 rounded bg-black/20 max-h-[50vh] overflow-auto">
                <CompactJsonView value={step.output} />
              </div>
            </details>
          )}
        </div>
      ))}
    </div>
  )
}

export function WorkflowRunsPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const [searchParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [expandedId, setExpandedId] = useState<string | null>(searchParams.get('run'))
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set())
  const qc = useQueryClient()

  const cancelMutation = useMutation({
    mutationFn: (runId: string) => workflowsApi.cancelRun(runId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['app-workflow-runs', orgId, appId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (ids: string[]) => workflowsApi.deleteRuns(orgId!, appId!, ids),
    onSuccess: () => {
      setSelectedIds(new Set())
      qc.invalidateQueries({ queryKey: ['app-workflow-runs', orgId, appId] })
    },
  })

  const toggleSelected = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (next.has(id)) next.delete(id)
      else next.add(id)
      return next
    })
  }

  useEffect(() => {
    const runId = searchParams.get('run')
    if (runId) {
      setExpandedId(runId)
      setTimeout(() => document.getElementById(`run-${runId}`)?.scrollIntoView({ behavior: 'smooth', block: 'center' }), 300)
    }
  }, [])

  const { data: runs = [], isLoading, refetch, isFetching } = useQuery<WorkflowRunWithName[]>({
    queryKey: ['app-workflow-runs', orgId, appId],
    queryFn: () => workflowsApi.listAppRuns(orgId!, appId!),
    enabled: !!orgId && !!appId,
    refetchInterval: 15_000,
  })

  const q = search.trim().toLowerCase()
  const filtered = q
    ? runs.filter((r) =>
        r.workflow_name.toLowerCase().includes(q) ||
        r.status.toLowerCase().includes(q) ||
        r.trigger_type.toLowerCase().includes(q),
      )
    : runs

  const visibleIds = filtered.map((r) => r.id)
  const allVisibleSelected = visibleIds.length > 0 && visibleIds.every((id) => selectedIds.has(id))
  const someVisibleSelected = visibleIds.some((id) => selectedIds.has(id))

  const toggleAllVisible = () => {
    setSelectedIds((prev) => {
      const next = new Set(prev)
      if (allVisibleSelected) {
        visibleIds.forEach((id) => next.delete(id))
      } else {
        visibleIds.forEach((id) => next.add(id))
      }
      return next
    })
  }

  const handleBulkDelete = () => {
    const ids = Array.from(selectedIds)
    if (ids.length === 0) return
    if (!window.confirm(`Delete ${ids.length} run${ids.length === 1 ? '' : 's'}? This also removes their step traces and any pending approvals. This can't be undone.`)) return
    deleteMutation.mutate(ids)
  }

  return (
    <div>
      <PageHeader
        title="Workflow Runs"
        description="Execution history and traces for all workflows in this app"
        actions={
          <div className="flex items-center gap-2">
            {selectedIds.size > 0 && (
              <Button
                variant="outline"
                size="sm"
                onClick={handleBulkDelete}
                disabled={deleteMutation.isPending}
                className="text-destructive border-destructive/40 hover:bg-destructive/10 hover:text-destructive"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Delete {selectedIds.size}
              </Button>
            )}
            <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>
              <RefreshCw className={cn('h-3.5 w-3.5', isFetching && 'animate-spin')} />
              Refresh
            </Button>
          </div>
        }
      />

      <div className="mb-4 relative max-w-sm">
        <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-3.5 w-3.5 text-muted-foreground pointer-events-none" />
        <Input
          placeholder="Search by workflow, status, trigger…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          className="pl-8 h-8 text-sm"
        />
      </div>

      {isLoading ? (
        <div className="space-y-2">
          {[...Array(5)].map((_, i) => (
            <div key={i} className="h-14 rounded-lg border border-border bg-card animate-pulse" />
          ))}
        </div>
      ) : filtered.length === 0 ? (
        <div className="flex flex-col items-center justify-center py-16 text-center text-muted-foreground">
          <Clock className="h-8 w-8 mb-3 opacity-40" />
          <p className="text-sm font-medium">{q ? 'No runs match your search' : 'No runs yet'}</p>
          {!q && <p className="text-xs mt-1">Runs will appear here once workflows are triggered.</p>}
        </div>
      ) : (
        <div className="rounded-lg border border-border overflow-hidden">
          {/* Select-all bar */}
          <div className="flex items-center gap-3 px-4 py-2 border-b border-border bg-muted/30">
            <input
              type="checkbox"
              checked={allVisibleSelected}
              ref={(el) => { if (el) el.indeterminate = !allVisibleSelected && someVisibleSelected }}
              onChange={toggleAllVisible}
              className="h-3.5 w-3.5 rounded border-border accent-primary cursor-pointer"
              title={allVisibleSelected ? 'Deselect all' : 'Select all visible'}
            />
            <span className="text-xs text-muted-foreground">
              {selectedIds.size > 0
                ? `${selectedIds.size} selected`
                : `${filtered.length} run${filtered.length === 1 ? '' : 's'}`}
            </span>
          </div>

          {filtered.map((run) => (
            <div key={run.id} id={`run-${run.id}`} className={cn('border-b border-border last:border-0', expandedId === run.id && 'bg-card/60')}>
              <div className="flex items-center gap-3 px-4 py-3">
                <input
                  type="checkbox"
                  checked={selectedIds.has(run.id)}
                  onChange={() => toggleSelected(run.id)}
                  onClick={(e) => e.stopPropagation()}
                  className="h-3.5 w-3.5 rounded border-border accent-primary cursor-pointer shrink-0"
                />
                <button
                  className="flex-1 flex items-center gap-3 text-left hover:bg-white/5 transition-colors min-w-0"
                  onClick={() => setExpandedId(expandedId === run.id ? null : run.id)}
                >
                  {run.status === 'running'
                    ? <Loader2 className="h-4 w-4 text-blue-400 animate-spin shrink-0" />
                    : STATUS_ICON[run.status] ?? <Clock className="h-4 w-4 text-muted-foreground shrink-0" />}

                  <div className="flex-1 min-w-0">
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-medium text-foreground truncate">{run.workflow_name}</span>
                      <Badge variant={run.status === 'running' ? 'secondary' : STATUS_BADGE[run.status] ?? 'secondary'} className="text-[10px] px-1.5 py-0 shrink-0">
                        {run.status.replace(/_/g, ' ')}
                      </Badge>
                    </div>
                    <div className="flex items-center gap-3 mt-0.5 text-xs text-muted-foreground">
                      <span>{new Date(run.triggered_at).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit' })}</span>
                      <span>·</span>
                      <span>{run.trigger_name ?? run.trigger_type.replace(/_/g, ' ')}</span>
                      <span>·</span>
                      <span>{run.steps_succeeded}/{run.steps_total} steps</span>
                      {run.duration_ms != null && <span>· {run.duration_ms < 1000 ? `${run.duration_ms}ms` : `${(run.duration_ms / 1000).toFixed(1)}s`}</span>}
                      {run.error && <span className="text-destructive truncate max-w-[200px]">· {run.error}</span>}
                    </div>
                  </div>

                  {expandedId === run.id
                    ? <ChevronDown className="h-4 w-4 text-muted-foreground shrink-0" />
                    : <ChevronRight className="h-4 w-4 text-muted-foreground shrink-0" />}
                </button>

                {run.status === 'running' && (
                  <button
                    onClick={() => cancelMutation.mutate(run.id)}
                    disabled={cancelMutation.isPending}
                    className="shrink-0 text-[11px] px-2 py-1 rounded border border-destructive/40 text-destructive hover:bg-destructive/10 transition-colors"
                  >
                    Cancel
                  </button>
                )}
              </div>

              {expandedId === run.id && <StepTrace runId={run.id} />}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
