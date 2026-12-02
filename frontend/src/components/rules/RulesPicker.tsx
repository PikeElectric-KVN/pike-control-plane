import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Shield, Plus, Trash2, ExternalLink } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'
import { rulesApi, type Rule, type RuleBinding, type RuleScope, type RuleSeverity } from '@/api/rules'
import { Button } from '@/components/ui/button'
import { Modal } from '@/components/ui/modal'

const SEVERITY_STYLES: Record<RuleSeverity, string> = {
  error: 'bg-destructive/15 text-destructive border-destructive/30',
  warning: 'bg-warning/15 text-warning border-warning/30',
  info: 'bg-info/15 text-info border-info/30',
}

interface RulesPickerProps {
  appId: string
  scope: RuleScope
  scopeId: string
  // Optional: pre-fill the binding params when attaching. Caller knows what
  // makes sense in its context (e.g. form field id, column key, etc.).
  defaultParams?: Record<string, unknown> | null
  // Optional: filter the library to only show rules scoped to a specific
  // table (e.g. the table this form/grid is bound to).
  filterTableId?: string | null
  // Optional: filter the library to only show rules of a specific kind.
  filterKind?: string | null
  // Heading text — defaults to "Rules". Forms/grids can call this "Field rules"
  // or "Column rules" for clarity.
  title?: string
}

export function RulesPicker({
  appId,
  scope,
  scopeId,
  defaultParams,
  filterTableId,
  filterKind,
  title = 'Rules',
}: RulesPickerProps) {
  const qc = useQueryClient()
  const navigate = useNavigate()
  const { orgId } = useParams<{ orgId: string }>()
  const [showPicker, setShowPicker] = useState(false)

  const { data: bindings = [] } = useQuery({
    queryKey: ['rule-bindings', appId, scope, scopeId],
    queryFn: () => rulesApi.listBindings(appId, scope, scopeId),
    enabled: !!appId && !!scopeId,
  })

  const { data: allRules = [] } = useQuery({
    queryKey: ['rules', appId],
    queryFn: () => rulesApi.list(appId),
    enabled: !!appId && showPicker,
  })

  const visibleLibraryRules = allRules.filter((r) => {
    // Hide already-bound rules
    if (bindings.some((b) => b.rule_id === r.id)) return false
    // Optional table filter — show unscoped + table-matching
    if (filterTableId && r.table_id && r.table_id !== filterTableId) return false
    // Optional kind filter
    if (filterKind && r.kind !== filterKind) return false
    return true
  })

  const attachMutation = useMutation({
    mutationFn: (rule: Rule) =>
      rulesApi.createBinding(appId, {
        rule_id: rule.id,
        scope,
        scope_id: scopeId,
        params: defaultParams ?? null,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['rule-bindings', appId, scope, scopeId] })
      setShowPicker(false)
    },
  })

  const detachMutation = useMutation({
    mutationFn: (binding: RuleBinding) => rulesApi.deleteBinding(binding.id),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['rule-bindings', appId, scope, scopeId] })
    },
  })

  const patchMutation = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Parameters<typeof rulesApi.updateBinding>[1] }) =>
      rulesApi.updateBinding(id, patch),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['rule-bindings', appId, scope, scopeId] })
    },
  })

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <p className="text-xs font-semibold uppercase tracking-widest text-muted-foreground flex items-center gap-1.5 min-w-0">
          <Shield className="h-3.5 w-3.5 shrink-0" />
          <span className="truncate">{title}</span>
        </p>
        <Button
          size="sm"
          variant="outline"
          onClick={() => setShowPicker(true)}
          className="h-7 text-xs whitespace-nowrap shrink-0"
        >
          <Plus className="h-3 w-3 mr-1" />
          Attach
        </Button>
      </div>

      {bindings.length === 0 ? (
        <p className="text-[11px] text-muted-foreground italic">
          No rules attached. Bound rules run automatically whenever this {scope.replace('_', ' ')} is evaluated.
        </p>
      ) : (
        <div className="space-y-1">
          {bindings.map((b) => (
            <div
              key={b.id}
              className={`rounded-md border border-border bg-surface/50 p-2 space-y-1.5 ${b.disabled ? 'opacity-50' : ''}`}
            >
              {/* Name row */}
              <div className="flex items-center gap-1.5 min-w-0">
                <Shield className="h-3 w-3 text-muted-foreground shrink-0" />
                <p className="text-xs font-medium text-foreground truncate flex-1" title={b.rule_name}>{b.rule_name}</p>
                <button
                  onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/rules/${b.rule_id}`)}
                  className="p-0.5 rounded text-muted-foreground hover:text-foreground hover:bg-white/5 transition-colors shrink-0"
                  title="Open rule"
                >
                  <ExternalLink className="h-3 w-3" />
                </button>
                <button
                  onClick={() => detachMutation.mutate(b)}
                  className="p-0.5 rounded text-muted-foreground hover:text-destructive hover:bg-destructive/10 transition-colors shrink-0"
                  title="Detach rule"
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </div>
              {/* Controls row */}
              <div className="flex items-center gap-1.5 flex-wrap">
                <select
                  value={b.fire_on ?? 'always'}
                  onChange={(e) => patchMutation.mutate({ id: b.id, patch: { fire_on: e.target.value as 'always' | 'create' | 'update' | 'delete' } })}
                  disabled={patchMutation.isPending}
                  className="h-6 text-[10px] bg-background border border-border rounded px-1"
                  title="When does this binding fire?"
                >
                  <option value="always">always</option>
                  <option value="create">on create</option>
                  <option value="update">on update</option>
                  <option value="delete">on delete</option>
                </select>
                <label className="flex items-center gap-1 text-[10px] text-muted-foreground cursor-pointer" title="Skip when the column value hasn't actually changed">
                  <input
                    type="checkbox"
                    checked={!!b.only_on_change}
                    onChange={(e) => patchMutation.mutate({ id: b.id, patch: { only_on_change: e.target.checked } })}
                    disabled={patchMutation.isPending}
                    className="h-3 w-3 rounded accent-primary"
                  />
                  on change only
                </label>
                <button
                  onClick={() => patchMutation.mutate({ id: b.id, patch: { disabled: !b.disabled } })}
                  className={`px-1.5 py-0.5 rounded text-[10px] border transition-colors ${
                    b.disabled
                      ? 'border-warning/40 bg-warning/10 text-warning'
                      : 'border-border text-muted-foreground hover:text-foreground'
                  }`}
                  title={b.disabled ? 'Re-enable binding' : 'Mute (keeps config, stops firing)'}
                >
                  {b.disabled ? 'Muted' : 'Mute'}
                </button>
              </div>
            </div>
          ))}
        </div>
      )}

      <Modal open={showPicker} onClose={() => setShowPicker(false)} title="Attach Rule" size="md">
        <div className="space-y-3">
          {visibleLibraryRules.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No more rules to attach.{' '}
              <button
                onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/rules`)}
                className="text-primary hover:underline"
              >
                Create a new rule
              </button>
              {' '}in the Rules library.
            </p>
          ) : (
            <div className="space-y-1.5 max-h-96 overflow-y-auto">
              {visibleLibraryRules.map((r) => (
                <button
                  key={r.id}
                  onClick={() => attachMutation.mutate(r)}
                  disabled={attachMutation.isPending}
                  className="w-full text-left flex items-start gap-2 p-3 rounded-md border border-border hover:border-primary/50 hover:bg-surface/50 transition-colors disabled:opacity-50"
                >
                  <Shield className="h-4 w-4 text-muted-foreground mt-0.5 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <p className="text-sm font-medium text-foreground truncate">{r.name}</p>
                      <span
                        className={`text-[9px] uppercase tracking-wide px-1 py-0.5 rounded border ${SEVERITY_STYLES[r.severity]}`}
                      >
                        {r.severity}
                      </span>
                    </div>
                    {r.description && (
                      <p className="text-[11px] text-muted-foreground line-clamp-2 mt-0.5">{r.description}</p>
                    )}
                  </div>
                </button>
              ))}
            </div>
          )}
          <div className="flex justify-end pt-2 border-t border-border">
            <Button variant="outline" onClick={() => setShowPicker(false)}>Close</Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
