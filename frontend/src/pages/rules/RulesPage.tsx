import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useNavigate, useParams } from 'react-router-dom'
import { Plus, Shield, Trash2, MapPin, ExternalLink } from 'lucide-react'
import { useState, useRef, useEffect } from 'react'
import { useForm } from 'react-hook-form'
import { rulesApi, type Rule, type RuleKind, type RuleSeverity } from '@/api/rules'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { EmptyState } from '@/components/ui/empty-state'
import { useAppPermissions } from '@/hooks/useAppPermissions'

const SCOPE_LABELS: Record<string, string> = {
  form_field: 'Form field',
  grid_column: 'Grid column',
  table: 'Table',
  workflow_step: 'Workflow step',
}

function bindingNavPath(orgId: string, appId: string, scope: string, resourceId: string): string | null {
  if (!resourceId) return null
  if (scope === 'form_field') return `/orgs/${orgId}/apps/${appId}/forms/${resourceId}`
  if (scope === 'grid_column') return `/orgs/${orgId}/apps/${appId}/data-grids/${resourceId}/edit`
  if (scope === 'table') return `/orgs/${orgId}/tables/${resourceId}`
  if (scope === 'workflow_step') return `/orgs/${orgId}/apps/${appId}/workflows/${resourceId}`
  return null
}

function BindingsPopover({ ruleId, bindingCount, orgId, appId }: { ruleId: string; bindingCount: number; orgId: string; appId: string }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  const navigate = useNavigate()

  const { data: bindings = [], isFetching } = useQuery({
    queryKey: ['rule-bindings-for-rule', ruleId],
    queryFn: () => rulesApi.listBindingsForRule(ruleId),
    enabled: open,
    staleTime: 30_000,
  })

  useEffect(() => {
    if (!open) return
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [open])

  return (
    <div ref={ref} className="relative">
      <button
        onClick={(e) => { e.stopPropagation(); setOpen((p) => !p) }}
        className="flex items-center gap-1 text-[11px] text-primary hover:underline"
        title="Show where this rule is bound"
      >
        <MapPin className="h-3 w-3" />
        bound to {bindingCount} place{bindingCount === 1 ? '' : 's'}
      </button>

      {open && (
        <div className="absolute left-0 top-full mt-1.5 z-50 w-64 rounded-lg border border-border bg-surface shadow-lg p-2 space-y-1" onClick={(e) => e.stopPropagation()}>
          <p className="text-[10px] uppercase tracking-widest text-muted-foreground px-1 pb-1">Bound locations</p>
          {isFetching ? (
            <p className="text-xs text-muted-foreground px-1 py-2">Loading…</p>
          ) : bindings.length === 0 ? (
            <p className="text-xs text-muted-foreground px-1 py-2 italic">No bindings found</p>
          ) : (
            bindings.map((b) => {
              const navPath = b.resource_id ? bindingNavPath(orgId, appId, b.scope, b.resource_id) : null
              const inner = (
                <>
                  <span className="shrink-0 mt-0.5 text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded border border-border bg-background text-muted-foreground">
                    {SCOPE_LABELS[b.scope] ?? b.scope}
                  </span>
                  <span className="flex-1 text-foreground truncate" title={b.scope_label ?? b.scope_id}>
                    {b.scope_label ?? b.scope_id}
                  </span>
                  {navPath && <ExternalLink className="shrink-0 h-3 w-3 text-muted-foreground" />}
                </>
              )
              return navPath ? (
                <button
                  key={b.id}
                  onClick={(e) => { e.stopPropagation(); setOpen(false); navigate(navPath) }}
                  className="w-full flex items-start gap-2 px-1 py-1 rounded hover:bg-muted/40 text-xs text-left cursor-pointer"
                >
                  {inner}
                </button>
              ) : (
                <div key={b.id} className="flex items-start gap-2 px-1 py-1 rounded hover:bg-muted/40 text-xs">
                  {inner}
                </div>
              )
            })
          )}
        </div>
      )}
    </div>
  )
}

const SEVERITY_STYLES: Record<RuleSeverity, string> = {
  error: 'bg-destructive/15 text-destructive border-destructive/30',
  warning: 'bg-warning/15 text-warning border-warning/30',
  info: 'bg-info/15 text-info border-info/30',
}

export function RulesPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const { can } = useAppPermissions(appId)
  const navigate = useNavigate()
  const qc = useQueryClient()
  const [showCreate, setShowCreate] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [ruleToDelete, setRuleToDelete] = useState<Rule | null>(null)
  const { register, handleSubmit, reset, watch } = useForm<{ name: string; description: string; kind: RuleKind }>({
    defaultValues: { kind: 'validation' },
  })
  const selectedKind = watch('kind')

  const { data: rules = [] } = useQuery({
    queryKey: ['rules', appId],
    queryFn: () => rulesApi.list(appId!),
    enabled: !!appId,
  })

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string; kind: RuleKind }) =>
      rulesApi.create(appId!, {
        name: data.name,
        description: data.description || null,
        kind: data.kind,
        severity: 'error',
        predicate_sql: data.kind === 'validation'
          ? '-- SELECT 1 FROM {table} WHERE <your condition>\n'
          : '',
        // Default rules start empty and are filled in the editor; an empty
        // default rule writes nothing.
        default_value_template: null,
        // Visibility rules need a structured predicate. Seed a placeholder
        // so backend validation (which requires `operator`) accepts the
        // create — the user then fills in field_id / value in the editor.
        predicate_json: data.kind === 'visibility'
          ? { field_id: '', operator: 'eq', value: '' }
          : null,
        // Formula rules are authored via field assignments in the editor — no
        // legacy single-expression seed (the old '0' placeholder made values
        // fall back to 0).
        formula_expression: null,
      }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ['rules', appId] })
      setShowCreate(false)
      setCreateError(null)
      reset()
      navigate(`/orgs/${orgId}/apps/${appId}/rules/${created.id}`)
    },
    onError: (err: { message?: string; response?: { data?: { detail?: string } } }) => {
      setCreateError(err?.response?.data?.detail ?? err?.message ?? 'Failed to create rule.')
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (ruleId: string) => rulesApi.delete(ruleId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['rules', appId] })
      setRuleToDelete(null)
    },
  })

  return (
    <div>
      <PageHeader
        title="Rules"
        description="Reusable validation predicates. Bind a rule to forms, grid columns, or workflow branches — one definition, consistent behavior everywhere."
        actions={
          <Button size="sm" onClick={() => setShowCreate(true)} disabled={!can('rule', 'create')}>
            <Plus className="h-4 w-4" />
            New Rule
          </Button>
        }
      />

      {rules.length === 0 ? (
        <EmptyState
          icon={Shield}
          title="No rules yet"
          description="Rules are SQL-based predicates that can be attached to forms, grids, and workflows for consistent validation."
          action={{ label: 'Create Rule', onClick: () => setShowCreate(true) }}
        />
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
          {rules.map((r) => (
            <Card
              key={r.id}
              className="cursor-pointer hover:border-primary/50 transition-colors group/card relative"
              onClick={() => navigate(`/orgs/${orgId}/apps/${appId}/rules/${r.id}`)}
            >
              <div className="absolute top-2 right-2 flex gap-1 opacity-0 group-hover/card:opacity-100 transition-all">
                {can('rule', 'delete') && (
                  <button
                    onClick={(e) => { e.stopPropagation(); setRuleToDelete(r) }}
                    className="p-1 rounded text-muted-foreground/30 hover:text-destructive hover:bg-destructive/10 transition-colors"
                    title="Delete rule"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>
              <CardHeader>
                <CardTitle className="text-sm flex items-center gap-2 pr-8">
                  <Shield className="h-4 w-4 text-muted-foreground shrink-0" />
                  <span className="truncate">{r.name}</span>
                </CardTitle>
                {r.description && <CardDescription className="line-clamp-2">{r.description}</CardDescription>}
              </CardHeader>
              <CardContent>
                <div className="flex items-center gap-2 flex-wrap">
                  <span className="text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded border border-border bg-surface text-muted-foreground">
                    {r.kind}
                  </span>
                  {/* Severity only matters for validation rules — defaults
                      fire silently and visibility just hides/shows. */}
                  {r.kind === 'validation' && (
                    <span
                      className={`text-[10px] uppercase tracking-wide px-1.5 py-0.5 rounded border ${SEVERITY_STYLES[r.severity]}`}
                    >
                      {r.severity}
                    </span>
                  )}
                  {r.binding_count === 0 ? (
                    <span className="text-[11px] text-muted-foreground">unbound</span>
                  ) : (
                    <BindingsPopover ruleId={r.id} bindingCount={r.binding_count} orgId={orgId!} appId={appId!} />
                  )}
                </div>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal open={!!ruleToDelete} onClose={() => setRuleToDelete(null)} title="Delete Rule" size="sm">
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Are you sure you want to delete{' '}
            <span className="font-semibold text-foreground">{ruleToDelete?.name}</span>?{' '}
            {ruleToDelete && ruleToDelete.binding_count > 0 && (
              <span className="text-destructive">
                This rule is currently bound to {ruleToDelete.binding_count} place
                {ruleToDelete.binding_count === 1 ? '' : 's'} — those bindings will also be removed.
              </span>
            )}
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setRuleToDelete(null)}>Cancel</Button>
            <Button
              variant="destructive"
              isLoading={deleteMutation.isPending}
              onClick={() => ruleToDelete && deleteMutation.mutate(ruleToDelete.id)}
            >
              Delete
            </Button>
          </div>
        </div>
      </Modal>

      <Modal open={showCreate} onClose={() => { setShowCreate(false); setCreateError(null) }} title="Create Rule" size="sm">
        <form onSubmit={handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <div>
            <label className="text-sm font-medium text-foreground block mb-1">Kind</label>
            <select
              {...register('kind')}
              className="w-full h-9 rounded-md border border-border bg-background px-2 text-sm"
            >
              <option value="validation">Validation — predicate that blocks save on failure</option>
              <option value="default">Default value — fills the bound field when empty</option>
              <option value="visibility">Visibility — shows/hides a field as the user types</option>
              <option value="formula">Formula — reusable Pike formula attached to a formula column</option>
            </select>
          </div>
          <Input
            label="Rule Name"
            placeholder={
              selectedKind === 'default' ? 'e.g. default_status_pending'
              : selectedKind === 'visibility' ? 'e.g. show_when_status_active'
              : selectedKind === 'formula' ? 'e.g. full_name_concat'
              : 'e.g. no_negative_quantity'
            }
            required
            {...register('name')}
          />
          <Textarea
            label="Description"
            placeholder={
              selectedKind === 'default' ? 'What value does this rule supply, and to which field?'
              : selectedKind === 'visibility' ? 'When should the bound field be shown? Fill in the predicate after creating.'
              : selectedKind === 'formula' ? 'What does this formula compute? Refine the expression after creating.'
              : 'What does this rule enforce? You can refine the SQL after creating.'
            }
            {...register('description')}
          />
          {createError && <p className="text-sm text-destructive">{createError}</p>}
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => { setShowCreate(false); setCreateError(null) }}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending}>Create &amp; Edit</Button>
          </div>
        </form>
      </Modal>
    </div>
  )
}
