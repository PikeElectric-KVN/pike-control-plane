import { Plus, Trash2 } from 'lucide-react'
import type { ConditionTree, ConditionClause } from '@/api/rules'
import type { Field } from '@/types'

/**
 * Visual builder for a recursive condition tree:
 *
 *    {all: [...]} | {any: [...]} | {not: tree} | ConditionClause
 *
 * Renders one level at a time with "+ clause" / "+ group" buttons.
 * Group rows let the user toggle their child arrays between `all`
 * (every leaf must pass) and `any` (one is enough).
 *
 * Used by visibility-kind rule editor + the optional "when" gate on
 * default-kind rules. The same tree gets evaluated server-side by
 * `_evaluate_condition_tree` and client-side by `evaluateConditionTree`.
 */

const OPERATORS: Array<{ value: ConditionClause['operator']; label: string }> = [
  { value: 'eq', label: 'equals' },
  { value: 'neq', label: 'does not equal' },
  { value: 'gt', label: '>' },
  { value: 'gte', label: '≥' },
  { value: 'lt', label: '<' },
  { value: 'lte', label: '≤' },
  { value: 'contains', label: 'contains' },
  { value: 'not_contains', label: "doesn't contain" },
  { value: 'starts_with', label: 'starts with' },
  { value: 'ends_with', label: 'ends with' },
  { value: 'regex', label: 'matches regex' },
  { value: 'not_empty', label: 'is not empty' },
  { value: 'empty', label: 'is empty' },
]

function isClause(node: ConditionTree | ConditionClause): node is ConditionClause {
  return typeof node === 'object' && node !== null && !('all' in node) && !('any' in node) && !('not' in node)
}

function isGroup(node: ConditionTree | ConditionClause): node is { all: Array<ConditionTree | ConditionClause> } | { any: Array<ConditionTree | ConditionClause> } {
  return typeof node === 'object' && node !== null && (('all' in node) || ('any' in node))
}

function groupOp(node: object): 'all' | 'any' | null {
  if ('all' in node) return 'all'
  if ('any' in node) return 'any'
  return null
}

const ROLE_FIELD_ID = '__current_role_id__'

function emptyClause(fields: Field[], roleChoices?: RoleChoice[]): ConditionClause {
  const firstField = roleChoices?.length ? ROLE_FIELD_ID : (fields[0]?.id ?? '')
  return { field_id: firstField, operator: 'eq', value: '' }
}

interface RoleChoice {
  value: string
  label: string
}

interface Props {
  value: ConditionTree | null
  onChange: (next: ConditionTree | null) => void
  fields: Field[]
  depth?: number
  readOnly?: boolean
  roleChoices?: RoleChoice[]
  /** Default operator when a new group is created (default: 'all'). Pass
   *  'any' for validation predicates where "fail if ANY condition is true"
   *  is the more common intent. */
  defaultGroupOp?: 'all' | 'any'
}

export function ConditionTreeBuilder({ value, onChange, fields, depth = 0, readOnly = false, roleChoices, defaultGroupOp = 'all' }: Props) {
  // Normalize: a null tree shows the "+ Add condition" placeholder.
  if (!value) {
    return (
      <div className="rounded-md border border-dashed border-border bg-card/40 p-3 text-xs">
        <p className="text-muted-foreground mb-2">No condition — rule fires unconditionally.</p>
        {!readOnly && (
          <div className="flex items-center gap-2">
            <button
              onClick={() => onChange(emptyClause(fields, roleChoices))}
              className="h-7 px-2 rounded border border-border text-xs hover:bg-muted/50 flex items-center gap-1"
            >
              <Plus className="h-3 w-3" /> Add clause
            </button>
            <button
              onClick={() => onChange({ [defaultGroupOp]: [emptyClause(fields, roleChoices)] } as ConditionTree)}
              className="h-7 px-2 rounded border border-border text-xs hover:bg-muted/50 flex items-center gap-1"
            >
              <Plus className="h-3 w-3" /> Add group
            </button>
          </div>
        )}
      </div>
    )
  }

  // Single bare clause at the root — render it inline.
  if (isClause(value)) {
    return (
      <ClauseRow
        clause={value}
        fields={fields}
        roleChoices={roleChoices}
        onChange={(next) => onChange(next)}
        onWrapInGroup={(op) => onChange({ [op]: [value] } as ConditionTree)}
        onRemove={() => onChange(null)}
        depth={depth}
        readOnly={readOnly}
      />
    )
  }

  // not(child) wrapper.
  if ('not' in value) {
    return (
      <div className="rounded-md border border-border bg-card/40 p-2 space-y-2">
        <div className="flex items-center justify-between text-[10px] uppercase tracking-widest text-muted-foreground">
          <span>NOT (negate the inner condition)</span>
          {!readOnly && (
            <button
              onClick={() => onChange(value.not as ConditionTree)}
              className="text-destructive hover:underline normal-case"
            >
              Unwrap
            </button>
          )}
        </div>
        <ConditionTreeBuilder
          value={value.not as ConditionTree}
          onChange={(next) => onChange(next ? { not: next } : null)}
          fields={fields}
          depth={depth + 1}
          readOnly={readOnly}
          roleChoices={roleChoices}
          defaultGroupOp={defaultGroupOp}
        />
      </div>
    )
  }

  // {all|any} group.
  const op = groupOp(value)!
  // Cast through `unknown` because the discriminated union above doesn't
  // narrow on `op` (TS can't see the runtime correlation). The runtime
  // check is sound — groupOp returned 'all' iff value has an `all` key.
  const children = (op === 'all'
    ? (value as { all: Array<ConditionTree | ConditionClause> }).all
    : (value as { any: Array<ConditionTree | ConditionClause> }).any) ?? []
  const updateChildren = (next: Array<ConditionTree | ConditionClause>) =>
    onChange({ [op]: next } as ConditionTree)

  return (
    <div className="rounded-md border border-border bg-card/40 p-2 space-y-2">
      <div className="flex items-center justify-between gap-2">
        <select
          value={op}
          onChange={(e) => {
            const newOp = e.target.value as 'all' | 'any'
            onChange({ [newOp]: children } as ConditionTree)
          }}
          disabled={readOnly}
          className={`h-7 text-[11px] bg-background border border-border rounded px-2 disabled:opacity-100 disabled:cursor-default ${readOnly ? 'appearance-none' : ''}`}
        >
          <option value="all">ALL of the following must be true</option>
          <option value="any">ANY of the following must be true</option>
        </select>
        {depth > 0 && !readOnly && (
          <button
            onClick={() => onChange(null)}
            className="p-1 rounded text-muted-foreground/40 hover:text-destructive"
            title="Remove group"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        )}
      </div>

      <div className="space-y-1.5 pl-3 border-l-2 border-border/50">
        {children.length === 0 && (
          <p className="text-[11px] text-muted-foreground italic px-1 py-1">
            Group is empty — add a clause below.
          </p>
        )}
        {children.map((child: ConditionTree | ConditionClause, idx: number) => {
          const replace = (next: ConditionTree | ConditionClause | null) => {
            if (next === null) {
              updateChildren(children.filter((_: ConditionTree | ConditionClause, i: number) => i !== idx))
            } else {
              updateChildren(children.map((c: ConditionTree | ConditionClause, i: number) => (i === idx ? next : c)))
            }
          }
          if (isClause(child)) {
            return (
              <ClauseRow
                key={idx}
                clause={child}
                fields={fields}
                roleChoices={roleChoices}
                onChange={(next) => replace(next)}
                onRemove={() => replace(null)}
                onWrapInGroup={(grp) => replace({ [grp]: [child] } as ConditionTree)}
                defaultGroupOp={defaultGroupOp}
                depth={depth + 1}
                readOnly={readOnly}
              />
            )
          }
          if (isGroup(child) || (typeof child === 'object' && 'not' in child)) {
            return (
              <ConditionTreeBuilder
                key={idx}
                value={child as ConditionTree}
                onChange={(next) => replace(next ?? null)}
                fields={fields}
                depth={depth + 1}
                readOnly={readOnly}
                roleChoices={roleChoices}
                defaultGroupOp={defaultGroupOp}
              />
            )
          }
          return null
        })}
      </div>

      {!readOnly && (
        <div className="flex items-center gap-1.5 pl-3">
          <button
            onClick={() => updateChildren([...children, emptyClause(fields, roleChoices)])}
            className="h-6 px-2 rounded border border-border text-[10px] hover:bg-muted/50 flex items-center gap-1"
          >
            <Plus className="h-2.5 w-2.5" /> Clause
          </button>
          <button
            onClick={() => updateChildren([...children, { [defaultGroupOp]: [emptyClause(fields, roleChoices)] } as ConditionTree])}
            className="h-6 px-2 rounded border border-border text-[10px] hover:bg-muted/50 flex items-center gap-1"
          >
            <Plus className="h-2.5 w-2.5" /> Group
          </button>
          <button
            onClick={() => updateChildren([...children, { not: emptyClause(fields, roleChoices) }])}
            className="h-6 px-2 rounded border border-border text-[10px] hover:bg-muted/50 flex items-center gap-1"
          >
            <Plus className="h-2.5 w-2.5" /> NOT
          </button>
        </div>
      )}
    </div>
  )
}

function ClauseRow({
  clause, fields, roleChoices, onChange, onRemove, onWrapInGroup, defaultGroupOp = 'all', depth, readOnly = false,
}: {
  clause: ConditionClause
  fields: Field[]
  roleChoices?: RoleChoice[]
  onChange: (next: ConditionClause) => void
  onRemove: () => void
  onWrapInGroup: (op: 'all' | 'any') => void
  defaultGroupOp?: 'all' | 'any'
  depth: number
  readOnly?: boolean
}) {
  const needsValue = clause.operator !== 'empty' && clause.operator !== 'not_empty'
  const isRoleField = clause.field_id === ROLE_FIELD_ID
  return (
    <div className="flex items-center gap-1.5 flex-wrap">
      <select
        value={clause.field_id}
        onChange={(e) => onChange({ ...clause, field_id: e.target.value, value: '' })}
        disabled={readOnly}
        className={`h-7 text-xs bg-background border border-border rounded px-2 min-w-[140px] disabled:opacity-100 disabled:cursor-default ${readOnly ? 'appearance-none' : ''}`}
      >
        <option value="">— field —</option>
        {roleChoices?.length && (
          <option value={ROLE_FIELD_ID}>Current user role</option>
        )}
        {fields.map((f) => (
          <option key={f.id} value={f.id}>{f.label || f.name}</option>
        ))}
      </select>
      <select
        value={clause.operator}
        onChange={(e) => onChange({ ...clause, operator: e.target.value as ConditionClause['operator'] })}
        disabled={readOnly}
        className={`h-7 text-xs bg-background border border-border rounded px-2 disabled:opacity-100 disabled:cursor-default ${readOnly ? 'appearance-none' : ''}`}
      >
        {OPERATORS.map((o) => (
          <option key={o.value} value={o.value}>{o.label}</option>
        ))}
      </select>
      {needsValue && isRoleField && roleChoices?.length ? (
        <select
          value={clause.value ?? ''}
          onChange={(e) => onChange({ ...clause, value: e.target.value })}
          disabled={readOnly}
          className={`h-7 text-xs bg-background border border-border rounded px-2 flex-1 min-w-[140px] disabled:opacity-100 disabled:cursor-default ${readOnly ? 'appearance-none' : ''}`}
        >
          <option value="">— role —</option>
          {roleChoices.map((r) => (
            <option key={r.value} value={r.value}>{r.label}</option>
          ))}
        </select>
      ) : needsValue ? (
        <input
          value={clause.value ?? ''}
          onChange={(e) => onChange({ ...clause, value: e.target.value })}
          placeholder="value"
          disabled={readOnly}
          className="h-7 px-2 text-xs bg-background border border-border rounded flex-1 min-w-[100px] disabled:opacity-100 disabled:cursor-default"
        />
      ) : null}
      {depth === 0 && !readOnly && (
        <button
          onClick={() => onWrapInGroup(defaultGroupOp)}
          className="h-6 px-2 rounded border border-border text-[10px] hover:bg-muted/50"
          title="Wrap in a group so you can add more clauses"
        >
          + Group
        </button>
      )}
      {!readOnly && (
        <button
          onClick={onRemove}
          className="p-1 rounded text-muted-foreground/40 hover:text-destructive"
          title="Remove clause"
        >
          <Trash2 className="h-3 w-3" />
        </button>
      )}
    </div>
  )
}
