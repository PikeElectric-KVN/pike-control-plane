import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Calendar, User as UserIcon, Check, X } from 'lucide-react'
import { resolveDefaultValue } from '@/utils/defaults'
import { validationRulesApi, type ValidationRule } from '@/api/validationRules'
import { lookupsApi, type LookupOption } from '@/api/lookups'
import { cn } from '@/utils/cn'

interface PreviewField {
  name: string
  label: string | null
  field_type: string
  default_value: string | null
}

interface Props {
  tableId: string
  field: PreviewField
  currentUserId: string | null
  /** Optional linked form name to surface in the preview footer. */
  linkedFormName?: string | null
  /** For lookup-typed fields: the configured lookup id, so the preview can
   *  show the actual resolved options. */
  lookupId?: string | null
}

export function FieldPreview({ tableId, field, currentUserId, linkedFormName, lookupId }: Props) {
  const { data: allRules = [] } = useQuery({
    queryKey: ['validation-rules', tableId],
    queryFn: () => validationRulesApi.list(tableId),
    enabled: !!tableId,
  })

  const { data: lookupOptions = [] } = useQuery({
    queryKey: ['lookup-options', lookupId],
    queryFn: () => lookupsApi.resolve(lookupId!),
    enabled: !!lookupId && field.field_type === 'lookup',
    staleTime: 60_000,
  })

  const fieldRules = useMemo(
    () => allRules.filter((r) => r.field_name === field.name && r.is_active),
    [allRules, field.name],
  )

  const resolvedDefault = useMemo(
    () => resolveDefaultValue(field.default_value, { currentUserId }),
    [field.default_value, currentUserId],
  )

  const samples = useMemo(() => generateSamples(fieldRules, resolvedDefault), [fieldRules, resolvedDefault])

  const displayLabel = field.label || field.name || '(unnamed)'

  return (
    <div className="space-y-4 text-sm">
      <p className="text-[11px] uppercase tracking-widest text-muted-foreground/60 font-medium">
        Preview
      </p>

      {/* Live input */}
      <div>
        <label className="block text-xs font-medium text-foreground mb-1">{displayLabel}</label>
        <FieldInputPreview type={field.field_type} value={resolvedDefault ?? ''} lookupOptions={lookupOptions} />
        {resolvedDefault != null && (
          <p className="text-[11px] text-muted-foreground mt-1">
            Default applied: <span className="font-mono text-foreground">{JSON.stringify(resolvedDefault)}</span>
          </p>
        )}
        {field.field_type === 'lookup' && lookupId && lookupOptions.length > 0 && (
          <div className="mt-2">
            <p className="text-[11px] font-medium text-foreground mb-1">Sample options ({lookupOptions.length})</p>
            <ul className="space-y-0.5 max-h-24 overflow-y-auto">
              {lookupOptions.slice(0, 5).map((o) => (
                <li key={o.value} className="text-[11px] text-muted-foreground truncate">
                  <span className="font-mono text-foreground">{o.label}</span>
                  {o.extras && Object.keys(o.extras).length > 0 && (
                    <span className="text-muted-foreground/70"> · {Object.keys(o.extras).join(', ')}</span>
                  )}
                </li>
              ))}
              {lookupOptions.length > 5 && (
                <li className="text-[11px] text-muted-foreground/60 italic">…and {lookupOptions.length - 5} more</li>
              )}
            </ul>
          </div>
        )}
        {field.field_type === 'lookup' && !lookupId && (
          <p className="text-[11px] text-muted-foreground/70 italic mt-1">No lookup selected.</p>
        )}
      </div>

      {/* Active rules */}
      <div>
        <p className="text-xs font-medium text-foreground mb-1.5">Active validation rules</p>
        {fieldRules.length === 0 ? (
          <p className="text-[11px] text-muted-foreground italic">None</p>
        ) : (
          <ul className="space-y-1">
            {fieldRules.map((r) => (
              <li key={r.id} className="text-[11px] text-foreground">
                • <span className="font-mono">{r.rule_type}</span>
                {r.rule_config && Object.entries(r.rule_config).map(([k, v]) => (
                  <span key={k} className="text-muted-foreground">{` ${k}=`}<span className="font-mono text-foreground">{String(v)}</span></span>
                ))}
              </li>
            ))}
          </ul>
        )}
      </div>

      {/* Sample test */}
      {samples.length > 0 && (
        <div>
          <p className="text-xs font-medium text-foreground mb-1.5">Sample test</p>
          <ul className="space-y-1">
            {samples.map((s, i) => (
              <li key={i} className="flex items-center gap-1.5 text-[11px]">
                {s.passes
                  ? <Check className="h-3 w-3 text-success shrink-0" />
                  : <X className="h-3 w-3 text-destructive shrink-0" />
                }
                <span className="font-mono truncate">{JSON.stringify(s.input)}</span>
                {!s.passes && s.failedRule && (
                  <span className="text-muted-foreground truncate">— fails {s.failedRule}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Linked form */}
      {linkedFormName && (
        <div>
          <p className="text-xs font-medium text-foreground mb-1">Linked form</p>
          <p className="text-[11px] text-muted-foreground">{linkedFormName}</p>
        </div>
      )}
    </div>
  )
}

// ─── Type-aware input preview ──────────────────────────────────────────────

function FieldInputPreview({
  type,
  value,
  lookupOptions = [],
}: {
  type: string
  value: string
  lookupOptions?: LookupOption[]
}) {
  const baseClass = 'w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm text-foreground'

  switch (type) {
    case 'boolean':
      return (
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={!!value && value !== 'false' && value !== '0'} readOnly className="rounded border-border" />
          <span className="text-xs text-muted-foreground">{value || '(default)'}</span>
        </label>
      )
    case 'date':
    case 'datetime':
      return (
        <div className={cn(baseClass, 'flex items-center gap-2')}>
          <Calendar className="h-3.5 w-3.5 text-muted-foreground" />
          <span className="text-xs text-foreground">{value || '(no value)'}</span>
        </div>
      )
    case 'user':
      return (
        <div className={cn(baseClass, 'flex items-center gap-2')}>
          <UserIcon className="h-3.5 w-3.5 text-muted-foreground" />
          <span className="text-xs text-foreground truncate">{value || '(no user)'}</span>
        </div>
      )
    case 'textarea':
      return <textarea readOnly value={value} placeholder="Text area…" rows={3} className={cn(baseClass, 'resize-none')} />
    case 'rich_text':
      return <textarea readOnly value={value} placeholder="Rich text…" rows={3} className={cn(baseClass, 'resize-none font-mono text-xs')} />
    case 'lookup': {
      // Match the value to a lookup option for a more realistic preview
      const matched = lookupOptions.find((o) => o.value === value || o.label === value)
      const displayed = matched ? matched.label : (value || (lookupOptions[0]?.label ?? '— choose —'))
      return (
        <div className={cn(baseClass, 'flex items-center justify-between')}>
          <span className="text-xs text-foreground truncate">{displayed}</span>
          <span className="text-muted-foreground">▾</span>
        </div>
      )
    }
    case 'select':
    case 'multi_select':
    case 'relation':
      return (
        <div className={cn(baseClass, 'flex items-center justify-between')}>
          <span className="text-xs text-foreground truncate">{value || '— choose —'}</span>
          <span className="text-muted-foreground">▾</span>
        </div>
      )
    case 'number':
      return <input readOnly type="number" value={value} className={baseClass} />
    case 'email':
      return <input readOnly type="email" value={value} placeholder="name@example.com" className={baseClass} />
    case 'url':
      return <input readOnly type="url" value={value} placeholder="https://" className={baseClass} />
    case 'phone':
      return <input readOnly type="tel" value={value} placeholder="(555) 123-4567" className={baseClass} />
    case 'file':
      return (
        <div className={cn(baseClass, 'text-xs text-muted-foreground')}>
          📎 (file upload)
        </div>
      )
    case 'formula':
      return (
        <div className={cn(baseClass, 'text-xs text-muted-foreground italic')}>
          (computed)
        </div>
      )
    default:
      return <input readOnly value={value} className={baseClass} />
  }
}

// ─── Sample generation ─────────────────────────────────────────────────────

interface Sample {
  input: string | number
  passes: boolean
  failedRule?: string
}

function generateSamples(rules: ValidationRule[], defaultValue: string | null): Sample[] {
  if (rules.length === 0) return []
  // Build a list of candidate inputs from rule configs, plus the default
  const candidates: (string | number)[] = []
  if (defaultValue && defaultValue !== '') candidates.push(defaultValue)

  for (const r of rules) {
    const cfg = (r.rule_config ?? {}) as Record<string, unknown>
    switch (r.rule_type) {
      case 'min_length': {
        const n = Number(cfg.min ?? 0)
        candidates.push('', 'a'.repeat(Math.max(0, n - 1)), 'a'.repeat(n))
        break
      }
      case 'max_length': {
        const n = Number(cfg.max ?? 0)
        candidates.push('a'.repeat(n), 'a'.repeat(n + 1))
        break
      }
      case 'min_value': {
        const n = Number(cfg.min ?? 0)
        candidates.push(n - 1, n, n + 1)
        break
      }
      case 'max_value': {
        const n = Number(cfg.max ?? 0)
        candidates.push(n - 1, n, n + 1)
        break
      }
      case 'regex': {
        // Just exercise the default and one common-failing literal
        candidates.push('abc')
        break
      }
      case 'required':
      case 'unique':
        candidates.push('value')
        break
    }
  }

  // De-dupe + cap
  const seen = new Set<string>()
  const unique = candidates.filter((v) => {
    const k = JSON.stringify(v)
    if (seen.has(k)) return false
    seen.add(k)
    return true
  }).slice(0, 5)

  return unique.map((input) => evaluateAgainstRules(input, rules))
}

function evaluateAgainstRules(input: string | number, rules: ValidationRule[]): Sample {
  for (const r of rules) {
    const cfg = (r.rule_config ?? {}) as Record<string, unknown>
    switch (r.rule_type) {
      case 'required':
        if (input === '' || input === null || input === undefined) return { input, passes: false, failedRule: 'required' }
        break
      case 'min_length':
        if (String(input).length < Number(cfg.min ?? 0)) return { input, passes: false, failedRule: 'min_length' }
        break
      case 'max_length':
        if (String(input).length > Number(cfg.max ?? 0)) return { input, passes: false, failedRule: 'max_length' }
        break
      case 'min_value': {
        const n = Number(input)
        if (!Number.isNaN(n) && n < Number(cfg.min ?? 0)) return { input, passes: false, failedRule: 'min_value' }
        break
      }
      case 'max_value': {
        const n = Number(input)
        if (!Number.isNaN(n) && n > Number(cfg.max ?? 0)) return { input, passes: false, failedRule: 'max_value' }
        break
      }
      case 'regex': {
        const pattern = String(cfg.pattern ?? '')
        if (pattern) {
          try {
            if (!new RegExp(`^${pattern}$`).test(String(input))) return { input, passes: false, failedRule: 'regex' }
          } catch {
            // invalid regex — skip
          }
        }
        break
      }
    }
  }
  return { input, passes: true }
}
