import { useState } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Plus, Trash2, ToggleLeft, ToggleRight, Sparkles, Pencil } from 'lucide-react'
import { validationRulesApi, type ValidationRule, type ValidationRuleCreate, type RuleType, type TriggerType } from '@/api/validationRules'
import { aiApi } from '@/api/ai'
import { viewsApi } from '@/api/views'
import { Modal } from '@/components/ui/modal'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { Field } from '@/types'

const RULE_TYPES: { value: RuleType; label: string }[] = [
  { value: 'required', label: 'Required' },
  { value: 'min_value', label: 'Min Value' },
  { value: 'max_value', label: 'Max Value' },
  { value: 'min_length', label: 'Min Length' },
  { value: 'max_length', label: 'Max Length' },
  { value: 'regex', label: 'Regex Pattern' },
  { value: 'unique', label: 'Unique' },
  { value: 'cross_field', label: 'Cross-Field Compare' },
  { value: 'custom_sql', label: 'Custom SQL' },
]

const TRIGGERS: { value: TriggerType; label: string }[] = [
  { value: 'all', label: 'All operations' },
  { value: 'create', label: 'Create only' },
  { value: 'update', label: 'Update only' },
  { value: 'delete', label: 'Delete only' },
]

interface Props {
  open: boolean
  onClose: () => void
  tableId: string
  appId: string
  fields: Field[]
}

function blankForm(): Partial<ValidationRuleCreate> {
  return { name: '', field_name: null, trigger: 'all', rule_type: 'required', rule_config: null, error_message: '', is_active: true }
}

function ruleToForm(rule: ValidationRule): Partial<ValidationRuleCreate> {
  return {
    name: rule.name,
    field_name: rule.field_name,
    trigger: rule.trigger as TriggerType,
    rule_type: rule.rule_type as RuleType,
    rule_config: rule.rule_config as Record<string, unknown> | null,
    error_message: rule.error_message,
    is_active: rule.is_active,
  }
}

export function ValidationRulesModal({ open, onClose, tableId, appId, fields }: Props) {
  const qc = useQueryClient()
  // null = closed, 'new' = creating, <ruleId> = editing that rule
  const [editingId, setEditingId] = useState<string | null>(null)
  const [form, setForm] = useState<Partial<ValidationRuleCreate>>(blankForm)
  const [aiPrompt, setAiPrompt] = useState('')
  const [aiError, setAiError] = useState<string | null>(null)

  const isOpen = editingId !== null
  const isNew = editingId === 'new'

  function openNew() {
    setEditingId('new')
    setForm(blankForm())
    setAiPrompt('')
    setAiError(null)
  }

  function openEdit(rule: ValidationRule) {
    setEditingId(rule.id)
    setForm(ruleToForm(rule))
    setAiPrompt('')
    setAiError(null)
  }

  function closeForm() {
    setEditingId(null)
    setForm(blankForm())
    setAiPrompt('')
    setAiError(null)
  }

  const aiSqlMutation = useMutation({
    mutationFn: () =>
      aiApi.generateValidationSQL(
        appId,
        aiPrompt,
        fields.map(f => ({ name: f.name, field_type: f.field_type })),
      ),
    onSuccess: (data) => {
      setForm(f => ({ ...f, rule_config: { ...(f.rule_config as Record<string, unknown> ?? {}), query: data.query } }))
      setAiPrompt('')
      setAiError(null)
    },
    onError: (err: unknown) => {
      setAiError((err as { message?: string }).message ?? 'AI generation failed.')
    },
  })

  const { data: rules = [] } = useQuery({
    queryKey: ['validation-rules', tableId],
    queryFn: () => validationRulesApi.list(tableId),
    enabled: open,
  })

  const { data: appViews = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId),
    enabled: open && !!appId,
  })

  const createMutation = useMutation({
    mutationFn: (data: ValidationRuleCreate) => validationRulesApi.create(tableId, data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['validation-rules', tableId] }); closeForm() },
  })

  const updateMutation = useMutation({
    mutationFn: ({ ruleId, data }: { ruleId: string; data: Partial<ValidationRuleCreate> }) =>
      validationRulesApi.update(tableId, ruleId, data),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['validation-rules', tableId] }); closeForm() },
  })

  const toggleMutation = useMutation({
    mutationFn: ({ ruleId, is_active }: { ruleId: string; is_active: boolean }) =>
      validationRulesApi.update(tableId, ruleId, { is_active }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['validation-rules', tableId] }),
  })

  const deleteMutation = useMutation({
    mutationFn: (ruleId: string) => validationRulesApi.delete(tableId, ruleId),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['validation-rules', tableId] }); if (!isNew) closeForm() },
  })

  function updateRuleConfig(key: string, value: string) {
    setForm(f => ({ ...f, rule_config: { ...(f.rule_config as Record<string, unknown> ?? {}), [key]: value } }))
  }

  function handleSave() {
    if (!form.name || !form.rule_type || !form.error_message) return
    if (isNew) {
      createMutation.mutate(form as ValidationRuleCreate)
    } else {
      updateMutation.mutate({ ruleId: editingId!, data: form })
    }
  }

  const cfg = form.rule_config as Record<string, string> | null

  function renderConfigFields() {
    switch (form.rule_type) {
      case 'min_value':
      case 'max_value': {
        const cfgKey = form.rule_type === 'min_value' ? 'min' : 'max'
        return (
          <Input
            label={form.rule_type === 'min_value' ? 'Minimum value' : 'Maximum value'}
            type="number"
            placeholder="0"
            value={cfg?.[cfgKey] ?? ''}
            onChange={e => updateRuleConfig(cfgKey, e.target.value)}
          />
        )
      }
      case 'min_length':
      case 'max_length': {
        const cfgKey = form.rule_type === 'min_length' ? 'min' : 'max'
        return (
          <Input
            label={form.rule_type === 'min_length' ? 'Minimum length' : 'Maximum length'}
            type="number"
            placeholder="0"
            value={cfg?.[cfgKey] ?? ''}
            onChange={e => updateRuleConfig(cfgKey, e.target.value)}
          />
        )
      }
      case 'regex':
        return (
          <Input
            label="Pattern (regex)"
            placeholder="^[A-Z]{2}[0-9]+$"
            value={cfg?.pattern ?? ''}
            onChange={e => updateRuleConfig('pattern', e.target.value)}
          />
        )
      case 'cross_field':
        return (
          <div className="space-y-2">
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Left field</label>
              <select
                className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                value={cfg?.left_field ?? ''}
                onChange={e => updateRuleConfig('left_field', e.target.value)}
              >
                <option value="">Select field…</option>
                {fields.map(f => <option key={f.id} value={f.name}>{f.name}</option>)}
              </select>
            </div>
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Operator</label>
              <select
                className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                value={cfg?.operator ?? 'lte'}
                onChange={e => updateRuleConfig('operator', e.target.value)}
              >
                {[['eq','='],['ne','≠'],['lt','<'],['lte','≤'],['gt','>'],['gte','≥']].map(([v,l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Right field</label>
              <select
                className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                value={cfg?.right_field ?? ''}
                onChange={e => updateRuleConfig('right_field', e.target.value)}
              >
                <option value="">Select field…</option>
                {fields.map(f => <option key={f.id} value={f.name}>{f.name}</option>)}
              </select>
            </div>
          </div>
        )
      case 'custom_sql':
        return (
          <div className="space-y-3">
            <div className="rounded border border-accent/30 bg-accent/5 p-3 space-y-2">
              <p className="text-xs font-medium text-accent flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5" />Generate with AI
              </p>
              <div className="flex gap-2">
                <input
                  className="flex-1 rounded border border-border bg-background px-2 py-1.5 text-sm placeholder:text-muted-foreground"
                  placeholder="e.g. No overlapping date ranges for the same project"
                  value={aiPrompt}
                  onChange={e => { setAiPrompt(e.target.value); setAiError(null) }}
                  onKeyDown={e => { if (e.key === 'Enter' && aiPrompt.trim()) { e.preventDefault(); aiSqlMutation.mutate() } }}
                />
                <Button size="sm" variant="outline" isLoading={aiSqlMutation.isPending} disabled={!aiPrompt.trim()} onClick={() => aiSqlMutation.mutate()}>
                  <Sparkles className="h-3.5 w-3.5" />Generate
                </Button>
              </div>
              {aiError && <p className="text-xs text-danger">{aiError}</p>}
            </div>
            <div className="space-y-1.5">
              <label className="text-xs text-muted-foreground block">SQL query — fails if any rows are returned</label>
              <textarea
                className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm font-mono resize-y min-h-[96px]"
                placeholder={`SELECT 1 FROM {table}\nWHERE project_id = :project_id\n  AND id != :id\n  AND budget + :amount > 10000`}
                value={cfg?.query ?? ''}
                onChange={e => updateRuleConfig('query', e.target.value)}
              />
              {appViews.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="text-[11px] text-muted-foreground">Insert view:</span>
                  {appViews.map((v) => (
                    <button
                      key={v.id}
                      type="button"
                      onClick={() => {
                        const current = (cfg?.query ?? '') as string
                        const insertion = `{view:${v.name}}`
                        const next = current ? `${current.replace(/\s*$/, '')} ${insertion}` : insertion
                        updateRuleConfig('query', next)
                      }}
                      className="rounded border border-border bg-muted/40 hover:bg-muted px-1.5 py-0.5 text-[11px] font-mono text-foreground transition-colors"
                      title={`Insert {view:${v.name}}`}
                    >
                      {v.name}
                    </button>
                  ))}
                </div>
              )}
              <p className="text-xs text-muted-foreground leading-relaxed">
                Use <code className="bg-muted px-1 rounded">{'{table}'}</code> for this table's name,{' '}
                <code className="bg-muted px-1 rounded">{'{view:NAME}'}</code> to inline a saved view as a subquery.
                Record fields as <code className="bg-muted px-1 rounded">:field_name</code>,
                current record as <code className="bg-muted px-1 rounded">:id</code>.
              </p>
            </div>
          </div>
        )
      default:
        return null
    }
  }

  return (
    <Modal open={open} onClose={onClose} title="Validation Rules" size="lg">
      <div className="space-y-3">
        {rules.length === 0 && !isOpen && (
          <p className="text-sm text-muted-foreground text-center py-4">No validation rules yet. Add one to enforce data quality.</p>
        )}

        {rules.map((rule: ValidationRule) => {
          const isEditing = editingId === rule.id
          return (
            <div key={rule.id} className={`rounded border bg-surface ${isEditing ? 'border-accent' : 'border-border'}`}>
              {/* Rule header row */}
              <div className="flex items-start justify-between gap-2 p-3">
                <div className="flex-1 min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-medium text-foreground truncate">{rule.name}</span>
                    <span className="text-xs text-muted-foreground bg-muted rounded px-1.5 py-0.5">{rule.rule_type}</span>
                    <span className="text-xs text-muted-foreground bg-muted rounded px-1.5 py-0.5">{rule.trigger}</span>
                    {!rule.is_active && <span className="text-xs text-warning bg-warning/10 rounded px-1.5 py-0.5">disabled</span>}
                  </div>
                  {rule.field_name && <p className="text-xs text-muted-foreground mt-0.5">Field: {rule.field_name}</p>}
                  <p className="text-xs text-danger mt-1">{rule.error_message}</p>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    className={`p-1 transition-colors ${isEditing ? 'text-accent' : 'text-muted-foreground hover:text-foreground'}`}
                    title="Edit"
                    onClick={() => isEditing ? closeForm() : openEdit(rule)}
                  >
                    <Pencil className="h-3.5 w-3.5" />
                  </button>
                  <button
                    className="text-muted-foreground hover:text-foreground transition-colors p-1"
                    title={rule.is_active ? 'Disable' : 'Enable'}
                    onClick={() => toggleMutation.mutate({ ruleId: rule.id, is_active: !rule.is_active })}
                  >
                    {rule.is_active
                      ? <ToggleRight className="h-5 w-5 text-accent" />
                      : <ToggleLeft className="h-5 w-5" />}
                  </button>
                  <button
                    className="text-muted-foreground hover:text-danger transition-colors p-1"
                    onClick={() => deleteMutation.mutate(rule.id)}
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              </div>

              {/* Inline edit form */}
              {isEditing && (
                <div className="border-t border-border px-3 pb-3 pt-3 space-y-3 bg-background/40 rounded-b">
                  <Input
                    label="Rule name"
                    value={form.name ?? ''}
                    onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
                  />
                  <div className="grid grid-cols-2 gap-3">
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">Field (optional)</label>
                      <select
                        className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                        value={form.field_name ?? ''}
                        onChange={e => setForm(f => ({ ...f, field_name: e.target.value || null }))}
                      >
                        <option value="">Row-level</option>
                        {fields.map(f => <option key={f.id} value={f.name}>{f.name}</option>)}
                      </select>
                    </div>
                    <div>
                      <label className="text-xs text-muted-foreground mb-1 block">Trigger</label>
                      <select
                        className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                        value={form.trigger ?? 'all'}
                        onChange={e => setForm(f => ({ ...f, trigger: e.target.value as TriggerType }))}
                      >
                        {TRIGGERS.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
                      </select>
                    </div>
                  </div>
                  <div>
                    <label className="text-xs text-muted-foreground mb-1 block">Rule type</label>
                    <select
                      className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                      value={form.rule_type ?? 'required'}
                      onChange={e => setForm(f => ({ ...f, rule_type: e.target.value as RuleType, rule_config: null }))}
                    >
                      {RULE_TYPES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
                    </select>
                  </div>
                  {renderConfigFields()}
                  <Input
                    label="Error message shown to user"
                    value={form.error_message ?? ''}
                    onChange={e => setForm(f => ({ ...f, error_message: e.target.value }))}
                  />
                  <div className="flex gap-2 justify-end">
                    <Button size="sm" variant="outline" onClick={closeForm}>Cancel</Button>
                    <Button size="sm" isLoading={updateMutation.isPending} onClick={handleSave}>
                      Save Changes
                    </Button>
                  </div>
                </div>
              )}
            </div>
          )
        })}

        {/* New rule form */}
        {isNew ? (
          <div className="rounded border border-accent bg-surface p-4 space-y-3">
            <p className="text-sm font-medium text-foreground">New Rule</p>
            <Input
              label="Rule name"
              placeholder="e.g. Name is required"
              value={form.name ?? ''}
              onChange={e => setForm(f => ({ ...f, name: e.target.value }))}
            />
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="text-xs text-muted-foreground mb-1 block">Field (optional)</label>
                <select
                  className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                  value={form.field_name ?? ''}
                  onChange={e => setForm(f => ({ ...f, field_name: e.target.value || null }))}
                >
                  <option value="">Row-level</option>
                  {fields.map(f => <option key={f.id} value={f.name}>{f.name}</option>)}
                </select>
              </div>
              <div>
                <label className="text-xs text-muted-foreground mb-1 block">Trigger</label>
                <select
                  className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                  value={form.trigger ?? 'all'}
                  onChange={e => setForm(f => ({ ...f, trigger: e.target.value as TriggerType }))}
                >
                  {TRIGGERS.map(t => <option key={t.value} value={t.value}>{t.label}</option>)}
                </select>
              </div>
            </div>
            <div>
              <label className="text-xs text-muted-foreground mb-1 block">Rule type</label>
              <select
                className="w-full rounded border border-border bg-background px-2 py-1.5 text-sm"
                value={form.rule_type ?? 'required'}
                onChange={e => setForm(f => ({ ...f, rule_type: e.target.value as RuleType, rule_config: null }))}
              >
                {RULE_TYPES.map(r => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
            </div>
            {renderConfigFields()}
            <Input
              label="Error message shown to user"
              placeholder="This field is required."
              value={form.error_message ?? ''}
              onChange={e => setForm(f => ({ ...f, error_message: e.target.value }))}
            />
            <div className="flex gap-2 justify-end">
              <Button size="sm" variant="outline" onClick={closeForm}>Cancel</Button>
              <Button size="sm" isLoading={createMutation.isPending} onClick={handleSave}>
                Save Rule
              </Button>
            </div>
          </div>
        ) : !isOpen ? (
          <Button size="sm" variant="outline" className="w-full" onClick={openNew}>
            <Plus className="h-4 w-4" />Add Rule
          </Button>
        ) : null}
      </div>
    </Modal>
  )
}
