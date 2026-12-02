import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import {
  Plus, Shield, Lock, Copy, Trash2, ChevronRight, Check, X,
  Eye, EyeOff, Pencil, Filter, AlertTriangle, LayoutDashboard, Database, Save,
} from 'lucide-react'
import { useState, useEffect } from 'react'
import { useForm } from 'react-hook-form'
import { rolesApi } from '@/api/roles'
import { tablesApi } from '@/api/tables'
import { dashboardsApi } from '@/api/reports'
import { membersApi } from '@/api/members'
import { Button } from '@/components/ui/button'
import { Badge } from '@/components/ui/badge'
import { Modal } from '@/components/ui/modal'
import { Input, Textarea } from '@/components/ui/input'
import { PageHeader } from '@/components/ui/page-header'
import { cn } from '@/utils/cn'
import type { Role, PermissionGrant, RowFilterCondition, RelatedRowFilter } from '@/types'
import type { ResourceType, ResourceAction, DataAction } from '@/types/role'
import {
  RESOURCE_TYPES, RESOURCE_LABELS, RESOURCE_ACTIONS, RESOURCE_ACTION_LABELS,
  DATA_ACTIONS, DATA_ACTION_LABELS,
  BUILTIN_GRANTS,
} from '@/types/role'

// ── Constants ────────────────────────────────────────────────────────────────

const FILTER_OPS = [
  { value: 'eq', label: '= equals' }, { value: 'neq', label: '≠ not equals' },
  { value: 'gt', label: '> greater than' }, { value: 'lt', label: '< less than' },
  { value: 'gte', label: '≥ greater or equal' }, { value: 'lte', label: '≤ less or equal' },
  { value: 'contains', label: '~ contains' }, { value: 'starts_with', label: '^ starts with' },
  { value: 'in', label: '∈ is one of' },
  { value: 'is_null', label: '∅ is empty' }, { value: 'is_not_null', label: '! is not empty' },
]

/** Plain-language summary of an `in_related` condition, which this editor
 *  shows but doesn't edit (the App Builder writes them). */
function describeRelated(cond: RowFilterCondition, tableName: (id: string) => string): string {
  const rel = (cond.value ?? {}) as Partial<RelatedRowFilter>
  const op = (o: string) => FILTER_OPS.find((x) => x.value === o)?.label.replace(/^\S+\s/, '') ?? o
  const parts = (rel.conditions ?? []).map((c) =>
    ['is_null', 'is_not_null'].includes(c.op) ? `${c.field} ${op(c.op)}` : `${c.field} ${op(c.op)} ${String(c.value ?? '')}`)
  return `${cond.field} links to a ${tableName(rel.table_id ?? '')} row where ${parts.join(` ${rel.logic ?? 'AND'} `) || '…'}`
}

// ── Permission Matrix ─────────────────────────────────────────────────────────

const RESOURCE_ACTION_COLORS: Record<ResourceAction, string> = {
  view: 'text-blue-400',
  create: 'text-green-400',
  edit: 'text-yellow-400',
  delete: 'text-red-400',
  run: 'text-purple-400',
}

const DATA_ACTION_COLORS: Record<DataAction, string> = {
  view: 'text-blue-400',
  create: 'text-green-400',
  edit: 'text-yellow-400',
  delete: 'text-red-400',
}

function PermissionMatrix({
  role, grants, onToggle, saving, isAdmin,
}: {
  role: Role
  grants: PermissionGrant[]
  onToggle: (resource: ResourceType | 'record', action: ResourceAction | DataAction, allowed: boolean, resourceId?: string | null) => void
  saving: boolean
  isAdmin: boolean
}) {
  function isGranted(resource: ResourceType, action: ResourceAction): boolean {
    if (role.is_builtin) {
      const bg = BUILTIN_GRANTS[role.name as keyof typeof BUILTIN_GRANTS] ?? []
      return bg.some((g) => g.resource_type === resource && g.action === action)
    }
    const match = grants.find((g) => g.resource_type === resource && g.action === action && g.resource_id == null)
    return match?.allowed ?? false
  }

  const canEdit = !role.is_builtin && isAdmin && !saving

  function ToggleCell({ resource, action }: { resource: ResourceType; action: ResourceAction }) {
    const granted = isGranted(resource, action)
    return (
      <button
        type="button"
        disabled={!canEdit}
        onClick={() => onToggle(resource, action, !granted)}
        className={cn(
          'mx-auto flex h-6 w-6 items-center justify-center rounded transition-colors',
          granted ? 'bg-success/20 text-success hover:bg-success/30' : 'bg-muted/20 text-muted-foreground/40 hover:bg-muted/40',
          !canEdit && 'cursor-not-allowed opacity-60',
        )}
        title={granted ? 'Allowed — click to deny' : 'Denied — click to allow'}
      >
        {granted ? <Check className="h-3.5 w-3.5" /> : <X className="h-3.5 w-3.5" />}
      </button>
    )
  }

  const ALL_RESOURCE_ACTIONS: ResourceAction[] = ['view', 'create', 'edit', 'delete', 'run']

  return (
    <div>
      <div className="rounded-md border border-border overflow-hidden">
        <table className="w-full text-sm border-separate border-spacing-0">
          <thead>
            <tr className="bg-muted/40 border-b border-border">
              <th className="text-left py-2 px-3 text-xs font-medium text-muted-foreground w-32">Resource</th>
              {ALL_RESOURCE_ACTIONS.map((action) => (
                <th key={action} className={cn('text-center py-2 px-2 text-xs font-medium w-20', RESOURCE_ACTION_COLORS[action])}>
                  {RESOURCE_ACTION_LABELS[action]}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {RESOURCE_TYPES.map((resource, ri) => (
              <tr key={resource} className={ri % 2 === 0 ? 'bg-surface/40' : 'bg-background'}>
                <td className="py-2.5 px-3 font-medium text-foreground text-sm">{RESOURCE_LABELS[resource]}</td>
                {ALL_RESOURCE_ACTIONS.map((action) => {
                  const available = RESOURCE_ACTIONS[resource].includes(action)
                  return (
                    <td key={action} className="text-center py-2.5 px-2">
                      {available
                        ? <ToggleCell resource={resource} action={action} />
                        : <span className="text-muted-foreground/20 text-xs">—</span>}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {role.is_builtin && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Lock className="h-3 w-3" />
          Built-in role permissions cannot be modified. Clone this role to customize.
        </p>
      )}
    </div>
  )
}

// ── Data Permissions Panel ────────────────────────────────────────────────────

function DataPermissionsPanel({ role, grants, onToggle, saving, isAdmin, tables }: {
  role: Role
  grants: PermissionGrant[]
  onToggle: (resource: 'record', action: DataAction, allowed: boolean, resourceId: string) => void
  saving: boolean
  isAdmin: boolean
  tables: Array<{ id: string; name: string }>
}) {
  function isGranted(action: DataAction, resourceId: string): boolean {
    if (role.is_builtin) {
      const bg = BUILTIN_GRANTS[role.name as keyof typeof BUILTIN_GRANTS] ?? []
      return bg.some((g) => g.resource_type === 'record' && g.action === action)
    }
    const specific = grants.find((g) => g.resource_type === 'record' && g.action === action && g.resource_id === resourceId)
    if (specific != null) return specific.allowed
    const wildcard = grants.find((g) => g.resource_type === 'record' && g.action === action && g.resource_id == null)
    return wildcard?.allowed ?? false
  }

  const canEdit = !role.is_builtin && isAdmin && !saving

  function ToggleCell({ action, tableId }: { action: DataAction; tableId: string }) {
    const granted = isGranted(action, tableId)
    return (
      <button
        type="button"
        disabled={!canEdit}
        onClick={() => onToggle('record', action, !granted, tableId)}
        className={cn(
          'mx-auto flex h-6 w-6 items-center justify-center rounded transition-colors',
          granted ? 'bg-success/20 text-success hover:bg-success/30' : 'bg-muted/20 text-muted-foreground/40 hover:bg-muted/40',
          !canEdit && 'cursor-not-allowed opacity-60',
        )}
        title={granted ? 'Allowed — click to deny' : 'Denied — click to allow'}
      >
        {granted ? <Check className="h-3.5 w-3.5" /> : <X className="h-3.5 w-3.5" />}
      </button>
    )
  }

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">Controls whether this role can read and write records per table. Field and row security restrictions apply on top of these.</p>
      {tables.length === 0 ? (
        <p className="text-sm text-muted-foreground py-4 text-center">No tables in this app yet.</p>
      ) : (
        <div className="rounded-md border border-border overflow-hidden">
          <table className="w-full text-sm border-separate border-spacing-0">
            <thead>
              <tr className="bg-muted/40 border-b border-border">
                <th className="text-left py-2 px-3 text-xs font-medium text-muted-foreground">Table</th>
                {DATA_ACTIONS.map((action) => (
                  <th key={action} className={cn('text-center py-2 px-2 text-xs font-medium w-20', DATA_ACTION_COLORS[action])}>
                    {DATA_ACTION_LABELS[action]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {tables.map((t, ti) => (
                <tr key={t.id} className={ti % 2 === 0 ? 'bg-surface/40' : 'bg-background'}>
                  <td className="py-2.5 px-3 font-medium text-foreground text-sm">{t.name}</td>
                  {DATA_ACTIONS.map((action) => (
                    <td key={action} className="text-center py-2.5 px-2">
                      <ToggleCell action={action} tableId={t.id} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {role.is_builtin && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Lock className="h-3 w-3" /> Built-in role permissions cannot be modified. Clone this role to customize.
        </p>
      )}
    </div>
  )
}

// ── Field Permissions Panel ───────────────────────────────────────────────────

function FieldPermissionsPanel({ roleId, appId, orgId, isBuiltin, isAdmin }: {
  roleId: string; appId: string; orgId: string; isBuiltin: boolean; isAdmin: boolean
}) {
  const qc = useQueryClient()
  const [selectedTableId, setSelectedTableId] = useState<string | null>(null)

  // Every table in the org, owned and sibling-app alike, each with its fields.
  const { data: allTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId, appId),
  })

  const { data: fieldPerms = [] } = useQuery({
    queryKey: ['field-permissions', roleId],
    queryFn: () => rolesApi.getFieldPermissions(orgId, appId, roleId),
  })

  const saveMutation = useMutation({
    mutationFn: (permissions: Array<{ field_id: string; is_hidden: boolean; is_readonly: boolean }>) =>
      rolesApi.batchSetFieldPermissions(orgId, appId, roleId, { permissions }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['field-permissions', roleId] }),
  })

  const selectedTable = allTables.find((t) => t.id === selectedTableId)
  const fields = selectedTable?.fields ?? []

  function getPerm(fieldId: string) {
    return fieldPerms.find((fp) => fp.field_id === fieldId)
  }

  function toggleField(fieldId: string, key: 'is_hidden' | 'is_readonly') {
    if (isBuiltin || !isAdmin) return
    const current = fieldPerms.find((fp) => fp.field_id === fieldId)
    const others = fieldPerms.filter((fp) => fp.field_id !== fieldId)
    const updated = {
      field_id: fieldId,
      is_hidden: current?.is_hidden ?? false,
      is_readonly: current?.is_readonly ?? false,
      [key]: !(current?.[key] ?? false),
    }
    const newPerms = (updated.is_hidden || updated.is_readonly) ? [...others, updated] : others
    saveMutation.mutate(newPerms.map(({ field_id, is_hidden, is_readonly }) => ({ field_id, is_hidden, is_readonly })))
  }

  return (
    <div className="space-y-4">
      <div>
        <label className="block text-xs font-medium text-muted-foreground mb-1.5 uppercase tracking-wide">Select Table</label>
        <div className="flex flex-wrap gap-2">
          {allTables.map((t) => (
            <button key={t.id} type="button" onClick={() => setSelectedTableId(t.id)}
              className={cn('px-3 py-1.5 rounded-md text-sm transition-colors',
                selectedTableId === t.id ? 'bg-primary/20 text-primary font-medium' : 'bg-muted/40 text-muted-foreground hover:bg-muted/60'
              )}>
              {t.name}
            </button>
          ))}
        </div>
      </div>

      {selectedTable ? (
        <div className="rounded-md border border-border overflow-hidden">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-muted/60 border-b border-border">
                <th className="text-left py-2 px-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Field</th>
                <th className="text-center py-2 px-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground w-24">
                  <span className="flex items-center justify-center gap-1"><EyeOff className="h-3 w-3" /> Hidden</span>
                </th>
                <th className="text-center py-2 px-3 text-xs font-semibold uppercase tracking-wide text-muted-foreground w-24">
                  <span className="flex items-center justify-center gap-1"><Lock className="h-3 w-3" /> Read-only</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {fields.map((field, fi) => {
                const perm = getPerm(field.id)
                return (
                  <tr key={field.id} className={fi % 2 === 0 ? 'bg-surface/40' : 'bg-background'}>
                    <td className="py-2 px-3">
                      <span className="font-medium text-foreground">{field.name}</span>
                      <span className="ml-2 text-xs text-muted-foreground">{field.field_type}</span>
                    </td>
                    <td className="text-center py-2 px-3">
                      <button type="button" disabled={isBuiltin || !isAdmin || saveMutation.isPending}
                        onClick={() => toggleField(field.id, 'is_hidden')}
                        className={cn('mx-auto flex h-6 w-6 items-center justify-center rounded transition-colors',
                          perm?.is_hidden ? 'bg-red-500/20 text-red-400 hover:bg-red-500/30' : 'bg-muted/40 text-muted-foreground hover:bg-muted/60',
                          (isBuiltin || !isAdmin) && 'cursor-not-allowed opacity-50'
                        )}>
                        {perm?.is_hidden ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                      </button>
                    </td>
                    <td className="text-center py-2 px-3">
                      <button type="button" disabled={isBuiltin || !isAdmin || saveMutation.isPending}
                        onClick={() => toggleField(field.id, 'is_readonly')}
                        className={cn('mx-auto flex h-6 w-6 items-center justify-center rounded transition-colors',
                          'bg-muted/40 text-muted-foreground hover:bg-muted/60',
                          (isBuiltin || !isAdmin) && 'cursor-not-allowed opacity-50'
                        )}>
                        {perm?.is_readonly ? <Lock className="h-3.5 w-3.5" /> : <Pencil className="h-3.5 w-3.5" />}
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      ) : (
        <p className="text-sm text-muted-foreground py-4 text-center">Select a table above to configure field-level permissions.</p>
      )}

      {isBuiltin && selectedTable && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Lock className="h-3 w-3" /> Built-in roles cannot have field restrictions.
        </p>
      )}
    </div>
  )
}

// ── Row Security Panel ────────────────────────────────────────────────────────

function RowSecurityPanel({ roleId, appId, orgId, isBuiltin, isAdmin }: {
  roleId: string; appId: string; orgId: string; isBuiltin: boolean; isAdmin: boolean
}) {
  const qc = useQueryClient()
  const [selectedTableId, setSelectedTableId] = useState<string | null>(null)
  const [editingConditions, setEditingConditions] = useState<RowFilterCondition[]>([])
  const [logic, setLogic] = useState<'AND' | 'OR'>('AND')
  const [isDirty, setIsDirty] = useState(false)

  // Every table in the org, owned and sibling-app alike, each with its fields.
  const { data: allTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId, appId),
  })

  const { data: rowFilters = [] } = useQuery({
    queryKey: ['row-filters', roleId],
    queryFn: () => rolesApi.getRowFilters(orgId, appId, roleId),
  })

  const saveMutation = useMutation({
    mutationFn: (filters: typeof rowFilters) =>
      rolesApi.batchSetRowFilters(orgId, appId, roleId, {
        filters: filters.map((f) => ({
          table_id: f.table_id,
          conditions: f.filter_expr.conditions,
          logic: f.filter_expr.logic,
        })),
      }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ['row-filters', roleId] }); setIsDirty(false) },
  })

  function selectTable(tableId: string) {
    setSelectedTableId(tableId)
    const existing = rowFilters.find((f) => f.table_id === tableId)
    setEditingConditions(existing?.filter_expr.conditions ?? [])
    setLogic(existing?.filter_expr.logic ?? 'AND')
    setIsDirty(false)
  }

  function addCondition() {
    setEditingConditions((prev) => [...prev, { field: '', op: 'eq', value: '' }])
    setIsDirty(true)
  }

  function updateCondition(idx: number, patch: Partial<RowFilterCondition>) {
    setEditingConditions((prev) => prev.map((c, i) => i === idx ? { ...c, ...patch } : c))
    setIsDirty(true)
  }

  function removeCondition(idx: number) {
    setEditingConditions((prev) => prev.filter((_, i) => i !== idx))
    setIsDirty(true)
  }

  function save() {
    if (!selectedTableId) return
    const others = rowFilters.filter((f) => f.table_id !== selectedTableId)
    const updated = editingConditions.length === 0 ? others : [
      ...others,
      { id: '', role_id: roleId, table_id: selectedTableId, filter_expr: { conditions: editingConditions, logic } },
    ]
    saveMutation.mutate(updated)
  }

  const selectedTable = allTables.find((t) => t.id === selectedTableId)
  const fields = selectedTable?.fields ?? []

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        Row security filters restrict which records this role can see. Use <code className="text-accent bg-accent/10 px-1 rounded text-[11px]">{'{{current_user}}'}</code> or <code className="text-accent bg-accent/10 px-1 rounded text-[11px]">{'{{current_user_email}}'}</code> to match the logged-in user.
      </p>

      <div>
        <label className="block text-xs font-medium text-muted-foreground mb-1.5 uppercase tracking-wide">Select Table</label>
        <div className="flex flex-wrap gap-2">
          {allTables.map((t) => {
            const hasFilter = rowFilters.some((f) => f.table_id === t.id)
            return (
              <button key={t.id} type="button" onClick={() => selectTable(t.id)}
                className={cn('px-3 py-1.5 rounded-md text-sm transition-colors flex items-center gap-1.5',
                  selectedTableId === t.id ? 'bg-primary/20 text-primary font-medium' : 'bg-muted/40 text-muted-foreground hover:bg-muted/60'
                )}>
                {t.name}
                {hasFilter && <Filter className="h-3 w-3 text-yellow-400" />}
              </button>
            )
          })}
        </div>
      </div>

      {selectedTable && (
        <div className="space-y-3">
          <div className="flex items-center gap-3">
            <span className="text-sm text-muted-foreground">Match</span>
            {(['AND', 'OR'] as const).map((l) => (
              <button key={l} type="button" disabled={isBuiltin || !isAdmin}
                onClick={() => { setLogic(l); setIsDirty(true) }}
                className={cn('px-2.5 py-1 rounded text-xs font-semibold transition-colors',
                  logic === l ? 'bg-primary text-primary-foreground' : 'bg-muted/40 text-muted-foreground hover:bg-muted/60'
                )}>
                {l}
              </button>
            ))}
            <span className="text-sm text-muted-foreground">of these conditions</span>
          </div>

          <div className="space-y-2">
            {editingConditions.map((cond, idx) => cond.op === 'in_related' ? (
              <div key={idx} className="flex items-center gap-2">
                <p className="flex-1 min-w-0 rounded-md border border-border bg-muted/30 text-sm px-2 py-1.5 text-foreground">
                  {describeRelated(cond, (id) => allTables.find((t) => t.id === id)?.name ?? 'linked table')}
                </p>
                <button type="button" disabled={isBuiltin || !isAdmin} onClick={() => removeCondition(idx)}
                  className="shrink-0 text-muted-foreground hover:text-destructive transition-colors">
                  <X className="h-4 w-4" />
                </button>
              </div>
            ) : (
              <div key={idx} className="flex items-center gap-2">
                <select value={cond.field} disabled={isBuiltin || !isAdmin}
                  onChange={(e) => updateCondition(idx, { field: e.target.value })}
                  className="flex-1 min-w-0 rounded-md border border-border bg-surface-raised text-sm px-2 py-1.5 text-foreground">
                  <option value="">Select field…</option>
                  {fields.map((f) => <option key={f.id} value={f.name}>{f.name}</option>)}
                  <option value="{{current_user}}">{'{{current_user}}'} (dynamic)</option>
                </select>
                <select value={cond.op} disabled={isBuiltin || !isAdmin}
                  onChange={(e) => updateCondition(idx, { op: e.target.value as RowFilterCondition['op'] })}
                  className="w-40 rounded-md border border-border bg-surface-raised text-sm px-2 py-1.5 text-foreground">
                  {FILTER_OPS.map((op) => <option key={op.value} value={op.value}>{op.label}</option>)}
                </select>
                {!['is_null', 'is_not_null'].includes(cond.op) && (
                  <input value={String(cond.value ?? '')} disabled={isBuiltin || !isAdmin}
                    onChange={(e) => updateCondition(idx, { value: e.target.value })}
                    placeholder="value, {{current_user}} or {{current_user_email}}"
                    className="flex-1 min-w-0 rounded-md border border-border bg-surface-raised text-sm px-2 py-1.5 text-foreground placeholder:text-muted-foreground" />
                )}
                <button type="button" disabled={isBuiltin || !isAdmin} onClick={() => removeCondition(idx)}
                  className="shrink-0 text-muted-foreground hover:text-destructive transition-colors">
                  <X className="h-4 w-4" />
                </button>
              </div>
            ))}
          </div>

          {!isBuiltin && isAdmin && (
            <div className="flex items-center gap-2 pt-1">
              <Button variant="outline" size="sm" onClick={addCondition}>
                <Plus className="h-3.5 w-3.5" /> Add Condition
              </Button>
              {isDirty && (
                <Button size="sm" onClick={save} isLoading={saveMutation.isPending}>Save Filter</Button>
              )}
              {editingConditions.length > 0 && (
                <Button variant="outline" size="sm" className="text-destructive border-destructive/30 hover:bg-destructive/10"
                  onClick={() => { setEditingConditions([]); setIsDirty(true) }}>
                  Clear Filter
                </Button>
              )}
            </div>
          )}
          {isBuiltin && (
            <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <Lock className="h-3 w-3" /> Built-in roles cannot have row security filters.
            </p>
          )}
        </div>
      )}

      {!selectedTable && (
        <p className="text-sm text-muted-foreground py-4 text-center">
          Select a table above to configure row-level security.
        </p>
      )}
    </div>
  )
}

// ── Page Visibility Panel ─────────────────────────────────────────────────────

function PageVisibilityPanel({ roleId, appId, orgId, isBuiltin, isAdmin, grants, onGrantsChange, saving }: {
  roleId: string; appId: string; orgId: string; isBuiltin: boolean; isAdmin: boolean
  grants: PermissionGrant[]; onGrantsChange: (g: PermissionGrant[]) => void; saving: boolean
}) {
  const { data: dashboards = [] } = useQuery({
    queryKey: ['dashboards', orgId, appId],
    queryFn: () => dashboardsApi.list(orgId, appId),
  })

  const wildcardGranted = grants.find(
    (g) => g.resource_type === 'dashboard' && g.action === 'view' && g.resource_id == null
  )?.allowed ?? false

  function isPageVisible(dashboardId: string): boolean {
    const specific = grants.find(
      (g) => g.resource_type === 'dashboard' && g.action === 'view' && g.resource_id === dashboardId
    )
    return specific != null ? specific.allowed : wildcardGranted
  }

  function togglePage(dashboardId: string, visible: boolean) {
    if (isBuiltin || !isAdmin || saving) return
    // Remove existing specific grant for this dashboard
    let updated = grants.filter(
      (g) => !(g.resource_type === 'dashboard' && g.action === 'view' && g.resource_id === dashboardId)
    )
    // Hiding: add a specific deny grant (overrides wildcard=true)
    // Showing: removing the specific deny is sufficient (falls back to wildcard)
    if (!visible) {
      updated = [...updated, { id: '', role_id: roleId, resource_type: 'dashboard' as const, resource_id: dashboardId, action: 'view' as const, allowed: false }]
    }
    onGrantsChange(updated)
  }

  const canEdit = !isBuiltin && isAdmin && !saving

  return (
    <div className="space-y-4">
      <p className="text-xs text-muted-foreground">
        Control which pages are visible to this role in the published app portal. Requires the Dashboard &gt; View wildcard permission to be enabled.
      </p>
      {!wildcardGranted && !isBuiltin && (
        <div className="flex items-center gap-2 rounded-md border border-warning/30 bg-warning/10 px-3 py-2 text-xs text-warning">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
          Dashboard &ldquo;View&rdquo; permission is off — no pages will be visible. Enable it in the Permissions tab first.
        </div>
      )}
      {dashboards.length === 0 ? (
        <p className="text-sm text-muted-foreground py-4 text-center">No pages found in this app.</p>
      ) : (
        <div className="rounded-md border border-border overflow-hidden">
          {dashboards.map((dashboard, di) => {
            const visible = isPageVisible(dashboard.id)
            return (
              <div key={dashboard.id} className={cn(
                'flex items-center justify-between px-4 py-3',
                di > 0 && 'border-t border-border',
                di % 2 === 0 ? 'bg-surface/40' : 'bg-background',
              )}>
                <div className="flex items-center gap-2">
                  <LayoutDashboard className="h-4 w-4 text-muted-foreground" />
                  <span className="text-sm text-foreground">{dashboard.name || 'Untitled Page'}</span>
                </div>
                <button
                  type="button"
                  disabled={!canEdit || !wildcardGranted}
                  onClick={() => togglePage(dashboard.id, !visible)}
                  className={cn(
                    'flex items-center gap-1.5 px-2.5 py-1 rounded text-xs font-medium transition-colors',
                    visible
                      ? 'bg-success/20 text-success hover:bg-success/30'
                      : 'bg-muted/20 text-muted-foreground hover:bg-muted/40',
                    (!canEdit || !wildcardGranted) && 'cursor-not-allowed opacity-60',
                  )}
                >
                  {visible
                    ? <><Eye className="h-3.5 w-3.5" /> Visible</>
                    : <><EyeOff className="h-3.5 w-3.5" /> Hidden</>}
                </button>
              </div>
            )
          })}
        </div>
      )}
      {isBuiltin && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Lock className="h-3 w-3" /> Built-in role page visibility cannot be modified. Clone this role to customize.
        </p>
      )}
    </div>
  )
}

// ── Role Detail ───────────────────────────────────────────────────────────────

type DetailTab = 'permissions' | 'data' | 'fields' | 'rows' | 'pages'

function RoleDetail({ role, orgId, appId, onDelete, onClone, isAdmin, onDirtyChange }: {
  role: Role; orgId: string; appId: string; onDelete: () => void; onClone: () => void; isAdmin: boolean
  onDirtyChange: (dirty: boolean) => void
}) {
  const qc = useQueryClient()
  const [tab, setTab] = useState<DetailTab>('permissions')
  const [draftGrants, setDraftGrants] = useState<PermissionGrant[] | null>(null)
  const [saveError, setSaveError] = useState<string | null>(null)

  const { data: grants = [] } = useQuery({
    queryKey: ['grants', role.id],
    queryFn: () => rolesApi.getGrants(orgId, appId, role.id),
    enabled: !role.is_builtin,
  })

  const effectiveGrants = draftGrants ?? grants
  const isDirty = draftGrants !== null

  useEffect(() => {
    onDirtyChange(isDirty)
    return () => onDirtyChange(false)
  }, [isDirty, onDirtyChange])

  // Every table in the org — grants are per-app, but any of them can be
  // referenced from this app, so all of them are grantable here.
  const { data: orgTables = [] } = useQuery({
    queryKey: ['tables', orgId, appId],
    queryFn: () => tablesApi.list(orgId, appId),
  })

  const allTables = orgTables.map((t) => ({
    id: t.id,
    name: t.name,
  }))

  const saveMutation = useMutation({
    mutationFn: (updatedGrants: PermissionGrant[]) =>
      rolesApi.batchSetGrants(orgId, appId, role.id, {
        grants: updatedGrants.map(({ resource_type, resource_id, action, allowed }) => ({
          resource_type, resource_id, action, allowed,
        })),
      }),
    onSuccess: (savedGrants) => {
      // The PUT returns the full, authoritative grant set. Write it straight into
      // the cache as the source of truth. We intentionally do NOT invalidate/refetch
      // here: the GET has a read-after-write lag that returns stale data and would
      // overwrite this correct state (the bug that made the UI revert until refresh).
      qc.setQueryData(['grants', role.id], savedGrants)
      setDraftGrants(null)
      setSaveError(null)
    },
    onError: (err: { response?: { data?: { detail?: string } }; message?: string }) => {
      setSaveError(err?.response?.data?.detail ?? err?.message ?? 'Failed to save permissions.')
    },
  })

  function handleToggle(resource: ResourceType | 'record', action: ResourceAction | DataAction, allowed: boolean, resourceId?: string | null) {
    const rid = resourceId ?? null
    const toggled: Array<{ resource_type: ResourceType | 'record'; action: ResourceAction | DataAction; allowed: boolean }> = [
      { resource_type: resource, action, allowed },
    ]

    // Enabling "run" on a resource → also enable view (only for resource-level grants)
    if (action === 'run' && allowed && !rid) {
      toggled.push({ resource_type: resource, action: 'view', allowed: true })
    }
    // Disabling view → also disable run (only for resource-level grants)
    if (action === 'view' && !allowed && resource !== 'record' && !rid) {
      toggled.push({ resource_type: resource, action: 'run', allowed: false })
    }

    let updated = [...effectiveGrants]
    for (const { resource_type, action: act, allowed: val } of toggled) {
      updated = updated.filter(
        (g) => !(g.resource_type === resource_type && g.action === act && g.resource_id === rid)
      )
      updated.push({ id: '', role_id: role.id, resource_type, resource_id: rid, action: act, allowed: val })
    }
    setDraftGrants(updated)
    setSaveError(null)
  }

  const TABS = [
    { id: 'permissions' as DetailTab, label: 'Permissions', icon: Shield },
    { id: 'data' as DetailTab, label: 'Data', icon: Database },
    { id: 'fields' as DetailTab, label: 'Field Security', icon: EyeOff },
    { id: 'rows' as DetailTab, label: 'Row Security', icon: Filter },
    { id: 'pages' as DetailTab, label: 'Page Visibility', icon: LayoutDashboard },
  ]

  return (
    <div className="flex flex-col h-full">
      <div className="flex items-center justify-between px-4 py-3 border-b border-border">
        <div>
          <div className="flex items-center gap-2">
            <h2 className="font-semibold text-foreground">{role.name}</h2>
            {role.is_builtin && (
              <Badge variant="secondary" className="flex items-center gap-1 text-xs">
                <Lock className="h-2.5 w-2.5" /> Built-in
              </Badge>
            )}
          </div>
          {role.description && <p className="text-xs text-muted-foreground mt-0.5">{role.description}</p>}
        </div>
        <div className="flex items-center gap-1.5">
          {isAdmin && !role.is_builtin && isDirty && (
            <>
              <Button size="sm" onClick={() => saveMutation.mutate(draftGrants!)} isLoading={saveMutation.isPending}>
                <Save className="h-3.5 w-3.5" /> Save
              </Button>
              <Button variant="outline" size="sm" disabled={saveMutation.isPending}
                onClick={() => { setDraftGrants(null); setSaveError(null) }} title="Discard changes">
                Discard
              </Button>
            </>
          )}
          {isAdmin && (
            <Button variant="outline" size="sm" onClick={onClone} title="Clone role">
              <Copy className="h-3.5 w-3.5" />
            </Button>
          )}
          {isAdmin && !role.is_builtin && (
            <Button variant="outline" size="sm"
              className="text-destructive border-destructive/30 hover:bg-destructive/10"
              onClick={onDelete} title="Delete role">
              <Trash2 className="h-3.5 w-3.5" />
            </Button>
          )}
        </div>
      </div>

      {saveError && (
        <div className="flex items-center gap-2 border-b border-destructive/20 bg-destructive/10 px-4 py-2 text-sm text-destructive">
          <AlertTriangle className="h-4 w-4 shrink-0" />
          {saveError}
        </div>
      )}
      {isDirty && !saveError && (
        <div className="border-b border-warning/20 bg-warning/10 px-4 py-2 text-xs text-warning">
          You have unsaved permission changes. Click Save to apply them.
        </div>
      )}

      <div className="flex border-b border-border px-4">
        {TABS.map((t) => (
          <button key={t.id} type="button" onClick={() => setTab(t.id)}
            className={cn('flex items-center gap-1.5 px-3 py-2.5 text-sm transition-colors border-b-2 -mb-px',
              tab === t.id ? 'border-primary text-primary font-medium' : 'border-transparent text-muted-foreground hover:text-foreground'
            )}>
            <t.icon className="h-3.5 w-3.5" />
            {t.label}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-y-auto p-4">
        {tab === 'permissions' && (
          <PermissionMatrix role={role} grants={effectiveGrants} onToggle={handleToggle} saving={saveMutation.isPending} isAdmin={isAdmin} />
        )}
        {tab === 'data' && (
          <DataPermissionsPanel
            role={role}
            grants={effectiveGrants}
            onToggle={handleToggle}
            saving={saveMutation.isPending}
            isAdmin={isAdmin}
            tables={allTables}
          />
        )}
        {tab === 'fields' && (
          <FieldPermissionsPanel roleId={role.id} appId={appId} orgId={orgId} isBuiltin={role.is_builtin} isAdmin={isAdmin} />
        )}
        {tab === 'rows' && (
          <RowSecurityPanel roleId={role.id} appId={appId} orgId={orgId} isBuiltin={role.is_builtin} isAdmin={isAdmin} />
        )}
        {tab === 'pages' && (
          <PageVisibilityPanel
            roleId={role.id}
            appId={appId}
            orgId={orgId}
            isBuiltin={role.is_builtin}
            isAdmin={isAdmin}
            grants={effectiveGrants}
            onGrantsChange={(updated) => { setDraftGrants(updated); setSaveError(null) }}
            saving={saveMutation.isPending}
          />
        )}
      </div>
    </div>
  )
}

// ── Role List Item ────────────────────────────────────────────────────────────

function RoleListItem({ role, selected, onClick, onClone }: {
  role: Role; selected: boolean; onClick: () => void; onClone?: () => void
}) {
  return (
    <div className={cn(
      'group w-full flex items-center gap-2 rounded-md px-2 py-2 text-sm transition-colors',
      selected ? 'bg-primary/15 text-primary font-medium' : 'text-sidebar-foreground hover:bg-sidebar-accent/10 hover:text-foreground',
    )}>
      <button type="button" onClick={onClick} className="flex-1 flex items-center gap-2 min-w-0 text-left">
        {role.is_builtin
          ? <Lock className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
          : <Shield className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
        <span className="flex-1 truncate">{role.name}</span>
        <ChevronRight className={cn('h-3.5 w-3.5 shrink-0 opacity-0 transition-opacity', selected && 'opacity-100')} />
      </button>
      {onClone && (
        <button
          type="button"
          onClick={(e) => { e.stopPropagation(); onClone() }}
          className="opacity-0 group-hover:opacity-100 transition-opacity p-0.5 rounded hover:bg-muted/40 text-muted-foreground hover:text-foreground shrink-0"
          title="Copy role"
        >
          <Copy className="h-3 w-3" />
        </button>
      )}
    </div>
  )
}

// ── Main Page ─────────────────────────────────────────────────────────────────

export function RolesPage() {
  const { orgId, appId } = useParams<{ orgId: string; appId: string }>()
  const qc = useQueryClient()

  const [selectedRoleId, setSelectedRoleId] = useState<string | null>(null)
  const [showCreate, setShowCreate] = useState(false)
  const [showClone, setShowClone] = useState<Role | null>(null)
  const [confirmDelete, setConfirmDelete] = useState<Role | null>(null)
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false)

  function selectRole(id: string) {
    if (hasUnsavedChanges && !window.confirm('You have unsaved permission changes. Discard them?')) return
    setHasUnsavedChanges(false)
    setSelectedRoleId(id)
  }

  useEffect(() => {
    if (!hasUnsavedChanges) return
    function onBeforeUnload(e: BeforeUnloadEvent) {
      e.preventDefault()
    }
    window.addEventListener('beforeunload', onBeforeUnload)
    return () => window.removeEventListener('beforeunload', onBeforeUnload)
  }, [hasUnsavedChanges])

  const createForm = useForm<{ name: string; description: string }>()
  const cloneForm = useForm<{ name: string }>()

  const { data: roles = [], isLoading } = useQuery({
    queryKey: ['roles', orgId, appId],
    queryFn: () => rolesApi.list(orgId!, appId!),
    enabled: !!orgId && !!appId,
  })

  const { data: myMembership } = useQuery({
    queryKey: ['my-membership', appId],
    queryFn: () => membersApi.myMembership(appId!),
    enabled: !!appId,
    staleTime: 0,
  })

  const isAdmin = myMembership?.role_name === 'Admin'
  const selectedRole = roles.find((r) => r.id === selectedRoleId) ?? null

  const createMutation = useMutation({
    mutationFn: (data: { name: string; description: string }) => rolesApi.create(orgId!, appId!, data),
    onSuccess: (role) => {
      qc.invalidateQueries({ queryKey: ['roles', orgId, appId] })
      setSelectedRoleId(role.id)
      setShowCreate(false)
      createForm.reset()
    },
  })

  const cloneMutation = useMutation({
    mutationFn: ({ roleId, name }: { roleId: string; name: string }) =>
      rolesApi.clone(orgId!, appId!, roleId, { name }),
    onSuccess: (role) => {
      qc.invalidateQueries({ queryKey: ['roles', orgId, appId] })
      setSelectedRoleId(role.id)
      setShowClone(null)
      cloneForm.reset()
    },
  })

  const deleteMutation = useMutation({
    mutationFn: (roleId: string) => rolesApi.delete(orgId!, appId!, roleId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['roles', orgId, appId] })
      if (selectedRoleId === confirmDelete?.id) setSelectedRoleId(null)
      setConfirmDelete(null)
    },
  })

  const builtinRoles = roles.filter((r) => r.is_builtin)
  const customRoles = roles.filter((r) => !r.is_builtin)

  return (
    <div className="flex flex-col h-full">
      <PageHeader
        title="Roles & Permissions"
        description="Fine-grained access control — resource permissions, column security, and row-level filters"
        actions={
          isAdmin && (
            <Button size="sm" onClick={() => setShowCreate(true)}>
              <Plus className="h-4 w-4" /> New Role
            </Button>
          )
        }
      />

      <div className="flex flex-1 overflow-hidden border-t border-border">
        {/* Sidebar */}
        <aside className="w-52 shrink-0 border-r border-border flex flex-col overflow-y-auto">
          {builtinRoles.length > 0 && (
            <div className="p-2 pt-3">
              <p className="px-2 mb-1 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">Built-in</p>
              {builtinRoles.map((role) => (
                <RoleListItem
                  key={role.id}
                  role={role}
                  selected={selectedRoleId === role.id}
                  onClick={() => selectRole(role.id)}
                  onClone={isAdmin ? () => { setShowClone(role); cloneForm.setValue('name', `${role.name} (copy)`) } : undefined}
                />
              ))}
            </div>
          )}
          <div className="p-2 flex-1">
            <p className="px-2 mb-1 text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">
              Custom {customRoles.length > 0 && `(${customRoles.length})`}
            </p>
            {isLoading ? (
              <div className="space-y-1 px-2 py-1">
                {[1, 2].map((i) => <div key={i} className="h-8 rounded bg-muted/40 animate-pulse" />)}
              </div>
            ) : customRoles.length === 0 ? (
              <p className="px-2 py-3 text-xs text-muted-foreground">No custom roles yet.</p>
            ) : (
              customRoles.map((role) => (
                <RoleListItem
                  key={role.id}
                  role={role}
                  selected={selectedRoleId === role.id}
                  onClick={() => selectRole(role.id)}
                  onClone={isAdmin ? () => { setShowClone(role); cloneForm.setValue('name', `${role.name} (copy)`) } : undefined}
                />
              ))
            )}
          </div>
        </aside>

        {/* Detail */}
        <main className="flex-1 overflow-hidden">
          {selectedRole ? (
            <RoleDetail key={selectedRole.id} role={selectedRole} orgId={orgId!} appId={appId!}
              onDelete={() => setConfirmDelete(selectedRole)}
              onClone={() => { setShowClone(selectedRole); cloneForm.setValue('name', `${selectedRole.name} (copy)`) }}
              isAdmin={isAdmin}
              onDirtyChange={setHasUnsavedChanges}
            />
          ) : (
            <div className="flex flex-col items-center justify-center h-full text-center p-8 text-muted-foreground">
              <Shield className="h-10 w-10 mb-3 opacity-30" />
              <p className="text-sm">Select a role to configure its permissions</p>
            </div>
          )}
        </main>
      </div>

      {/* Create modal */}
      <Modal open={showCreate} onClose={() => setShowCreate(false)} title="Create Custom Role" size="sm">
        <form onSubmit={createForm.handleSubmit((d) => createMutation.mutate(d))} className="space-y-4">
          <Input label="Role Name" placeholder="e.g. Data Analyst" required {...createForm.register('name')} />
          <Textarea label="Description" placeholder="What can members with this role do?" {...createForm.register('description')} />
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => setShowCreate(false)}>Cancel</Button>
            <Button type="submit" isLoading={createMutation.isPending}>Create Role</Button>
          </div>
        </form>
      </Modal>

      {/* Clone modal */}
      <Modal open={!!showClone} onClose={() => setShowClone(null)} title={`Clone "${showClone?.name}"`} size="sm">
        <form onSubmit={cloneForm.handleSubmit((d) => cloneMutation.mutate({ roleId: showClone!.id, name: d.name }))} className="space-y-4">
          <Input label="New Role Name" required {...cloneForm.register('name')} />
          <p className="text-xs text-muted-foreground">
            All permission grants, field restrictions, and row filters will be copied to the new role.
          </p>
          <div className="flex justify-end gap-2">
            <Button variant="outline" type="button" onClick={() => setShowClone(null)}>Cancel</Button>
            <Button type="submit" isLoading={cloneMutation.isPending}>Clone Role</Button>
          </div>
        </form>
      </Modal>

      {/* Delete confirm modal */}
      <Modal open={!!confirmDelete} onClose={() => setConfirmDelete(null)} title="Delete Role" size="sm">
        <div className="space-y-4">
          <div className="flex items-start gap-3 p-3 rounded-md bg-destructive/10 border border-destructive/20">
            <AlertTriangle className="h-4 w-4 text-destructive mt-0.5 shrink-0" />
            <div className="text-sm">
              <p className="font-medium text-destructive mb-1">This cannot be undone.</p>
              <p className="text-muted-foreground">
                Deleting <strong>{confirmDelete?.name}</strong> removes all its permission grants,
                field restrictions, and row filters. Members with this role will lose access.
              </p>
            </div>
          </div>
          <div className="flex justify-end gap-2">
            <Button variant="outline" onClick={() => setConfirmDelete(null)}>Cancel</Button>
            <Button variant="destructive"
              isLoading={deleteMutation.isPending}
              onClick={() => confirmDelete && deleteMutation.mutate(confirmDelete.id)}>
              Delete Role
            </Button>
          </div>
        </div>
      </Modal>
    </div>
  )
}
