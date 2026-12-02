import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { rulesApi, type RuleScope } from '@/api/rules'

interface FormulaRulePickerProps {
  appId: string
  scope: RuleScope
  scopeId: string
}

/**
 * Inline picker that attaches a formula-kind Rule to a column / form field.
 *
 * Used by Form Builder & DataGrid Builder when the user overrides a
 * column's effective type to "formula" — the column gains a reusable
 * formula by pointing at a Rule whose `formula_expression` overrides the
 * field's own `Field.formula` at evaluation time.
 *
 * Storage is the standard `rule_bindings` table (scope + scope_id), so this
 * component just creates / deletes a single binding rather than holding
 * any per-field state of its own.
 */
export function FormulaRulePicker({ appId, scope, scopeId }: FormulaRulePickerProps) {
  const qc = useQueryClient()

  // All formula-kind rules in the app — populates the dropdown.
  const { data: allRules = [] } = useQuery({
    queryKey: ['rules', appId],
    queryFn: () => rulesApi.list(appId),
    enabled: !!appId,
    staleTime: 30_000,
  })
  const formulaRules = allRules.filter((r) => r.kind === 'formula')

  // Bindings currently attached to this column/field, filtered to the
  // formula-kind ones. There's at most one formula rule per scope in
  // practice (extra ones would compete to override the same formula).
  const { data: bindings = [] } = useQuery({
    queryKey: ['rule-bindings', appId, scope, scopeId],
    queryFn: () => rulesApi.listBindings(appId, scope, scopeId),
    enabled: !!appId && !!scopeId,
    staleTime: 10_000,
  })
  const formulaBindings = bindings.filter((b) => {
    const rule = allRules.find((r) => r.id === b.rule_id)
    return rule?.kind === 'formula'
  })
  const currentBinding = formulaBindings[0]
  const currentRuleId = currentBinding?.rule_id ?? ''

  const createBinding = useMutation({
    mutationFn: (ruleId: string) =>
      rulesApi.createBinding(appId, { rule_id: ruleId, scope, scope_id: scopeId }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['rule-bindings', appId, scope, scopeId] }),
  })

  const deleteBinding = useMutation({
    mutationFn: (bindingId: string) => rulesApi.deleteBinding(bindingId),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['rule-bindings', appId, scope, scopeId] }),
  })

  // Pick = (1) remove the current formula binding if present and (2)
  // attach the newly-selected one. Empty pick = remove without re-attach.
  const pick = async (newRuleId: string) => {
    if (currentBinding) {
      await deleteBinding.mutateAsync(currentBinding.id)
    }
    if (newRuleId) {
      await createBinding.mutateAsync(newRuleId)
    }
  }

  if (formulaRules.length === 0) {
    return (
      <p className="text-[11px] text-warning italic">
        No formula rules in this app yet — create one under Rules first (Kind = Formula).
      </p>
    )
  }

  return (
    <div className="flex items-center gap-2">
      <select
        value={currentRuleId}
        onChange={(e) => pick(e.target.value)}
        disabled={createBinding.isPending || deleteBinding.isPending}
        className="h-7 text-xs bg-background border border-border rounded px-2 text-foreground focus:outline-none focus:ring-1 focus:ring-primary disabled:opacity-50"
      >
        <option value="">— no formula rule —</option>
        {formulaRules.map((r) => (
          <option key={r.id} value={r.id}>{r.name}</option>
        ))}
      </select>
      {!currentRuleId && (
        <span className="text-[11px] text-warning italic">
          Pick a formula rule, otherwise the field falls back to plain text.
        </span>
      )}
    </div>
  )
}
