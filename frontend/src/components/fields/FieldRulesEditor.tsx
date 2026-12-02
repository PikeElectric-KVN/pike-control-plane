import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronDown, ChevronUp, Plus, Trash2, Eye, EyeOff } from 'lucide-react'
import { Input } from '@/components/ui/input'
import { Button } from '@/components/ui/button'
import { cn } from '@/utils/cn'
import { validationRulesApi, type RuleType, type ValidationRule } from '@/api/validationRules'
import { viewsApi } from '@/api/views'

/** Rule types we surface in the field-scoped editor.
 *  cross_field stays in the standalone modal — it picks two fields, not one. */
const FIELD_RULE_TYPES: { value: RuleType; label: string; cfgHint?: string }[] = [
  { value: 'required',   label: 'Required',   cfgHint: 'Field must have a value' },
  { value: 'min_value',  label: 'Min value',  cfgHint: 'For numeric fields' },
  { value: 'max_value',  label: 'Max value',  cfgHint: 'For numeric fields' },
  { value: 'min_length', label: 'Min length', cfgHint: 'Character count' },
  { value: 'max_length', label: 'Max length', cfgHint: 'Character count' },
  { value: 'regex',      label: 'Regex',      cfgHint: 'Pattern to match' },
  { value: 'unique',     label: 'Unique',     cfgHint: 'No two records share this value' },
  { value: 'custom_sql', label: 'Custom SQL', cfgHint: 'Fail if SQL returns any row' },
]

interface FormContext {
  formField: { id: string; visibility_condition: { field_id: string; operator: string; value: string } | null }
  /** Other form fields (so visibility can target them) */
  siblingFields: Array<{ id: string; name: string }>
  onUpdate: (patch: { visibility_condition?: { field_id: string; operator: string; value: string } | null }) => void
}

interface Props {
  tableId: string
  appId?: string  // needed to list saved views for the custom_sql rule type
  fieldName: string  // current field's column name
  defaultValue: string
  onDefaultValueChange: (value: string) => void
  /** When supplied, renders the Visibility subsection (form-builder context only). */
  formContext?: FormContext | null
  /** When true, disables editing (form-builder context shows table rules read-only). */
  validationReadOnly?: boolean
  /** Called when the user clicks the "Edit in table" link in form-builder context. */
  onJumpToTableEditor?: () => void
}

export function FieldRulesEditor({
  tableId,
  appId,
  fieldName,
  defaultValue,
  onDefaultValueChange,
  formContext = null,
  validationReadOnly = false,
  onJumpToTableEditor,
}: Props) {
  const qc = useQueryClient()
  const [openSection, setOpenSection] = useState<'default' | 'validation' | 'visibility' | null>('default')
  const [adding, setAdding] = useState(false)
  const [draftRule, setDraftRule] = useState<Partial<ValidationRule>>({
    rule_type: 'required',
    rule_config: null,
    error_message: '',
    is_active: true,
  })

  const { data: allRules = [] } = useQuery({
    queryKey: ['validation-rules', tableId],
    queryFn: () => validationRulesApi.list(tableId),
    enabled: !!tableId,
  })

  const { data: appViews = [] } = useQuery({
    queryKey: ['views', appId],
    queryFn: () => viewsApi.list(appId!),
    enabled: !!appId,
  })

  // Only rules scoped to this field
  const fieldRules = allRules.filter((r) => r.field_name === fieldName)

  const createRule = useMutation({
    mutationFn: () =>
      validationRulesApi.create(tableId, {
        name: `${fieldName}.${draftRule.rule_type}`,
        field_name: fieldName,
        trigger: 'all',
        rule_type: draftRule.rule_type as RuleType,
        rule_config: draftRule.rule_config ?? null,
        error_message: draftRule.error_message || `${fieldName} failed ${draftRule.rule_type}`,
        is_active: true,
      }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['validation-rules', tableId] })
      setAdding(false)
      setDraftRule({ rule_type: 'required', rule_config: null, error_message: '', is_active: true })
    },
  })

  const updateRule = useMutation({
    mutationFn: ({ id, patch }: { id: string; patch: Partial<ValidationRule> }) =>
      validationRulesApi.update(tableId, id, patch),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['validation-rules', tableId] }),
  })

  const deleteRule = useMutation({
    mutationFn: (id: string) => validationRulesApi.delete(tableId, id),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['validation-rules', tableId] }),
  })

  const toggleSection = (s: 'default' | 'validation' | 'visibility') =>
    setOpenSection((prev) => (prev === s ? null : s))

  return (
    <div className="border border-border rounded-md">
      <div className="px-3 py-2 border-b border-border">
        <p className="text-xs font-medium text-muted-foreground uppercase tracking-wider">Rules</p>
      </div>

      {/* ─── Default value ─── */}
      <Section
        title="Default value"
        subtitle={defaultValue || 'Not set'}
        open={openSection === 'default'}
        onToggle={() => toggleSection('default')}
      >
        <Input
          value={defaultValue}
          onChange={(e) => onDefaultValueChange(e.target.value)}
          placeholder="e.g. Open  ·  7  ·  {{today}}"
        />
        <p className="text-[11px] text-muted-foreground mt-1">
          Tokens: <code className="font-mono text-[10px]">{'{{today}}'}</code>, <code className="font-mono text-[10px]">{'{{now}}'}</code>, <code className="font-mono text-[10px]">{'{{current_user}}'}</code>, <code className="font-mono text-[10px]">{'{{uuid}}'}</code>
        </p>
      </Section>

      {/* ─── Validation rules ─── */}
      <Section
        title="Validation"
        subtitle={`${fieldRules.length} rule${fieldRules.length !== 1 ? 's' : ''}`}
        open={openSection === 'validation'}
        onToggle={() => toggleSection('validation')}
      >
        {validationReadOnly ? (
          <div className="space-y-2">
            {fieldRules.length === 0 ? (
              <p className="text-xs text-muted-foreground italic">No validation rules.</p>
            ) : (
              fieldRules.map((r) => (
                <div key={r.id} className="text-xs text-foreground">
                  • <span className="font-mono">{r.rule_type}</span>
                  {r.rule_config && Object.keys(r.rule_config).length > 0 && (
                    <span className="text-muted-foreground"> {JSON.stringify(r.rule_config)}</span>
                  )}
                </div>
              ))
            )}
            {onJumpToTableEditor && (
              <button onClick={onJumpToTableEditor} className="text-xs text-primary hover:underline">
                Edit in table →
              </button>
            )}
          </div>
        ) : (
          <div className="space-y-2">
            {fieldRules.length === 0 && !adding && (
              <p className="text-xs text-muted-foreground italic">No validation rules yet.</p>
            )}
            {fieldRules.map((rule) => (
              <RuleRow
                key={rule.id}
                rule={rule}
                onToggleActive={() => updateRule.mutate({ id: rule.id, patch: { is_active: !rule.is_active } })}
                onDelete={() => deleteRule.mutate(rule.id)}
              />
            ))}
            {adding && (
              <div className="rounded-md border border-primary/40 bg-primary/5 p-2 space-y-2">
                <select
                  value={draftRule.rule_type}
                  onChange={(e) => setDraftRule({ ...draftRule, rule_type: e.target.value as RuleType, rule_config: null })}
                  className="w-full text-xs rounded border border-border bg-background px-2 py-1 text-foreground"
                >
                  {FIELD_RULE_TYPES.map((rt) => (
                    <option key={rt.value} value={rt.value}>{rt.label}</option>
                  ))}
                </select>
                <RuleConfigEditor
                  ruleType={draftRule.rule_type as RuleType}
                  config={(draftRule.rule_config as Record<string, string> | null) ?? null}
                  onChange={(cfg) => setDraftRule({ ...draftRule, rule_config: cfg })}
                  appViews={appViews}
                  fieldName={fieldName}
                />
                <Input
                  value={draftRule.error_message ?? ''}
                  onChange={(e) => setDraftRule({ ...draftRule, error_message: e.target.value })}
                  placeholder="Error message (shown to users)"
                />
                <div className="flex justify-end gap-1.5">
                  <Button variant="outline" size="sm" onClick={() => setAdding(false)}>Cancel</Button>
                  <Button size="sm" isLoading={createRule.isPending} onClick={() => createRule.mutate()}>
                    Add rule
                  </Button>
                </div>
              </div>
            )}
            {!adding && (
              <button
                onClick={() => setAdding(true)}
                className="flex items-center gap-1 text-xs text-primary hover:underline"
              >
                <Plus className="h-3 w-3" /> Add rule
              </button>
            )}
          </div>
        )}
      </Section>

      {/* ─── Visibility (form-context only) ─── */}
      {formContext && (
        <Section
          title="Visibility"
          subtitle={
            formContext.formField.visibility_condition
              ? `Show when ${formContext.formField.visibility_condition.field_id} ${formContext.formField.visibility_condition.operator} ${formContext.formField.visibility_condition.value || ''}`
              : 'Always visible'
          }
          open={openSection === 'visibility'}
          onToggle={() => toggleSection('visibility')}
        >
          <VisibilityEditor formContext={formContext} />
        </Section>
      )}
    </div>
  )
}

// ─── Helpers ───────────────────────────────────────────────────────────────

function Section({
  title,
  subtitle,
  open,
  onToggle,
  children,
}: {
  title: string
  subtitle?: string
  open: boolean
  onToggle: () => void
  children: React.ReactNode
}) {
  return (
    <div className="border-b border-border last:border-b-0">
      <button
        onClick={onToggle}
        className="w-full flex items-center justify-between px-3 py-2 text-left hover:bg-muted/30 transition-colors"
      >
        <div className="flex flex-col">
          <span className="text-sm font-medium text-foreground">{title}</span>
          {subtitle && <span className="text-[11px] text-muted-foreground truncate max-w-[260px]">{subtitle}</span>}
        </div>
        {open ? <ChevronUp className="h-3.5 w-3.5 text-muted-foreground" /> : <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />}
      </button>
      {open && <div className="px-3 pb-3">{children}</div>}
    </div>
  )
}

function RuleRow({
  rule,
  onToggleActive,
  onDelete,
}: {
  rule: ValidationRule
  onToggleActive: () => void
  onDelete: () => void
}) {
  const cfgEntries = rule.rule_config ? Object.entries(rule.rule_config) : []
  return (
    <div className={cn('flex items-start gap-2 rounded-md border border-border bg-surface px-2 py-1.5', !rule.is_active && 'opacity-50')}>
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-1.5 text-xs text-foreground">
          <span className="font-mono">{rule.rule_type}</span>
          {cfgEntries.map(([k, v]) => (
            <span key={k} className="text-muted-foreground">
              {k}: <span className="text-foreground font-mono">{String(v)}</span>
            </span>
          ))}
        </div>
        {rule.error_message && (
          <p className="text-[11px] text-muted-foreground mt-0.5 truncate">"{rule.error_message}"</p>
        )}
      </div>
      <button
        onClick={onToggleActive}
        title={rule.is_active ? 'Disable' : 'Enable'}
        className="p-0.5 text-muted-foreground/60 hover:text-foreground transition-colors"
      >
        {rule.is_active ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
      </button>
      <button
        onClick={onDelete}
        title="Delete rule"
        className="p-0.5 text-muted-foreground/40 hover:text-destructive transition-colors"
      >
        <Trash2 className="h-3.5 w-3.5" />
      </button>
    </div>
  )
}

function RuleConfigEditor({
  ruleType,
  config,
  onChange,
  appViews,
  fieldName,
}: {
  ruleType: RuleType
  config: Record<string, string> | null
  onChange: (cfg: Record<string, string> | null) => void
  appViews?: Array<{ id: string; name: string }>
  fieldName?: string
}) {
  const set = (key: string, value: string) => onChange({ ...(config ?? {}), [key]: value })

  switch (ruleType) {
    case 'required':
    case 'unique':
      return null  // no config
    case 'min_value':
      return <Input type="number" placeholder="Minimum value" value={config?.min ?? ''} onChange={(e) => set('min', e.target.value)} />
    case 'max_value':
      return <Input type="number" placeholder="Maximum value" value={config?.max ?? ''} onChange={(e) => set('max', e.target.value)} />
    case 'min_length':
      return <Input type="number" placeholder="Minimum length" value={config?.min ?? ''} onChange={(e) => set('min', e.target.value)} />
    case 'max_length':
      return <Input type="number" placeholder="Maximum length" value={config?.max ?? ''} onChange={(e) => set('max', e.target.value)} />
    case 'regex':
      return <Input placeholder="^[A-Z]{2}[0-9]+$" value={config?.pattern ?? ''} onChange={(e) => set('pattern', e.target.value)} />
    case 'custom_sql':
      return <CustomSqlConfigEditor config={config} onChange={onChange} appViews={appViews ?? []} fieldName={fieldName} />

    default:
      return <p className="text-[11px] text-muted-foreground italic">Configure this rule type in the cross-field rules dialog.</p>
  }
}

function VisibilityEditor({ formContext }: { formContext: FormContext }) {
  const v = formContext.formField.visibility_condition
  const update = (patch: Partial<{ field_id: string; operator: string; value: string }>) => {
    if (!v && !patch.field_id) return
    const next = { field_id: '', operator: 'eq', value: '', ...(v ?? {}), ...patch }
    formContext.onUpdate({ visibility_condition: next })
  }
  const clear = () => formContext.onUpdate({ visibility_condition: null })

  if (!v) {
    return (
      <button
        onClick={() =>
          formContext.onUpdate({
            visibility_condition: {
              field_id: formContext.siblingFields[0]?.id ?? '',
              operator: 'eq',
              value: '',
            },
          })
        }
        className="text-xs text-primary hover:underline"
      >
        + Add visibility rule
      </button>
    )
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5 text-xs text-foreground">
        <span className="text-muted-foreground">Show when</span>
        <select
          value={v.field_id}
          onChange={(e) => update({ field_id: e.target.value })}
          className="rounded border border-border bg-background px-1.5 py-1 text-xs"
        >
          {formContext.siblingFields.map((f) => (
            <option key={f.id} value={f.id}>{f.name}</option>
          ))}
        </select>
        <select
          value={v.operator}
          onChange={(e) => update({ operator: e.target.value })}
          className="rounded border border-border bg-background px-1.5 py-1 text-xs"
        >
          <option value="eq">=</option>
          <option value="neq">≠</option>
          <option value="not_empty">is set</option>
          <option value="empty">is empty</option>
        </select>
        {v.operator !== 'not_empty' && v.operator !== 'empty' && (
          <input
            value={v.value}
            onChange={(e) => update({ value: e.target.value })}
            className="flex-1 min-w-[80px] rounded border border-border bg-background px-1.5 py-1 text-xs"
            placeholder="value"
          />
        )}
      </div>
      <button onClick={clear} className="text-[11px] text-muted-foreground hover:text-destructive">
        Remove visibility rule
      </button>
    </div>
  )
}

// ─── Custom SQL editor with optional "pick a view" shortcut ─────────────────

function CustomSqlConfigEditor({
  config,
  onChange,
  appViews,
  fieldName,
}: {
  config: Record<string, string> | null
  onChange: (cfg: Record<string, string> | null) => void
  appViews: Array<{ id: string; name: string }>
  fieldName?: string
}) {
  // Local-only state for the view shortcut UI; not persisted in rule_config.
  const [shortcutView, setShortcutView] = useState('')
  const [shortcutColumn, setShortcutColumn] = useState(fieldName ?? '')
  const [shortcutPolarity, setShortcutPolarity] = useState<'must_exist' | 'must_not_exist'>('must_exist')

  const set = (key: string, value: string) => onChange({ ...(config ?? {}), [key]: value })

  const generateFromView = () => {
    if (!shortcutView) return
    const col = (shortcutColumn || fieldName || 'id').trim()
    const param = `:${(fieldName ?? 'id')}`
    const sql = shortcutPolarity === 'must_not_exist'
      // Fail when the value IS in the view → emit a row when match found
      ? `SELECT 1 FROM {view:${shortcutView}} WHERE ${col} = ${param} LIMIT 1`
      // Fail when the value is NOT in the view → emit a row when missing
      : `SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM {view:${shortcutView}} WHERE ${col} = ${param})`
    set('query', sql)
  }

  return (
    <div className="space-y-2">
      {appViews.length > 0 && (
        <div className="rounded-md border border-accent/30 bg-accent/5 p-2 space-y-1.5">
          <p className="text-[10px] font-semibold uppercase tracking-widest text-accent/80">Use a view (shortcut)</p>
          <div className="grid grid-cols-2 gap-1.5">
            <select
              value={shortcutView}
              onChange={(e) => setShortcutView(e.target.value)}
              className="rounded border border-border bg-background px-1.5 py-1 text-xs text-foreground"
            >
              <option value="">Pick a view…</option>
              {appViews.map((v) => (
                <option key={v.id} value={v.name}>{v.name}</option>
              ))}
            </select>
            <input
              value={shortcutColumn}
              onChange={(e) => setShortcutColumn(e.target.value)}
              placeholder="Match column in view"
              className="rounded border border-border bg-background px-1.5 py-1 text-xs text-foreground placeholder:text-muted-foreground/50"
            />
          </div>
          <div className="flex items-center gap-1.5 text-[11px]">
            <label className="flex items-center gap-1 cursor-pointer">
              <input
                type="radio"
                checked={shortcutPolarity === 'must_exist'}
                onChange={() => setShortcutPolarity('must_exist')}
              />
              <span>Must be in view</span>
            </label>
            <label className="flex items-center gap-1 cursor-pointer">
              <input
                type="radio"
                checked={shortcutPolarity === 'must_not_exist'}
                onChange={() => setShortcutPolarity('must_not_exist')}
              />
              <span>Must NOT be in view</span>
            </label>
            <button
              type="button"
              onClick={generateFromView}
              disabled={!shortcutView}
              className="ml-auto text-[10px] rounded bg-accent text-accent-foreground hover:bg-accent/90 disabled:opacity-40 disabled:cursor-not-allowed px-2 py-0.5 transition-colors"
            >
              Generate SQL
            </button>
          </div>
          <p className="text-[10px] text-muted-foreground">
            Matches <code className="font-mono">view.{shortcutColumn || fieldName || 'col'}</code> against this record's <code className="font-mono">{fieldName || 'field'}</code>.
          </p>
        </div>
      )}

      <textarea
        value={config?.query ?? ''}
        onChange={(e) => set('query', e.target.value)}
        placeholder={`SELECT 1 FROM {table}\nWHERE email = :email\n  AND id != :id`}
        className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-xs font-mono text-foreground placeholder:text-muted-foreground/50 resize-y min-h-[80px] focus:outline-none focus:ring-1 focus:ring-primary"
        spellCheck={false}
      />
      {appViews.length > 0 && (
        <div className="flex flex-wrap items-center gap-1">
          <span className="text-[10px] text-muted-foreground">Insert view:</span>
          {appViews.map((v) => (
            <button
              key={v.id}
              type="button"
              onClick={() => {
                const cur = (config?.query ?? '') as string
                const insertion = `{view:${v.name}}`
                set('query', cur ? `${cur.replace(/\s*$/, '')} ${insertion}` : insertion)
              }}
              className="rounded border border-border bg-muted/40 hover:bg-muted px-1.5 py-0.5 text-[10px] font-mono text-foreground transition-colors"
              title={`Insert {view:${v.name}}`}
            >
              {v.name}
            </button>
          ))}
        </div>
      )}
      <p className="text-[10px] text-muted-foreground leading-relaxed">
        <code className="font-mono">{'{table}'}</code> = this table,{' '}
        <code className="font-mono">{'{view:NAME}'}</code> = saved view as subquery,{' '}
        <code className="font-mono">:field_name</code> = record field,{' '}
        <code className="font-mono">:id</code> = record id. Rule fails if any row is returned.
      </p>
    </div>
  )
}
