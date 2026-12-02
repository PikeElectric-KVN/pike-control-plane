export type BuiltinRole = 'Viewer' | 'Contributor' | 'Admin'

export type ResourceType = 'table' | 'form' | 'report' | 'kanban' | 'schedule' | 'chart' | 'map' | 'dashboard' | 'workflow' | 'view' | 'ai' | 'lookup' | 'data_grid' | 'rule'
export type ResourceAction = 'view' | 'create' | 'edit' | 'delete' | 'run'
export type DataAction = 'view' | 'create' | 'edit' | 'delete'
// Keep ActionType as union for PermissionGrant compatibility
export type ActionType = ResourceAction | DataAction

export interface Role {
  id: string
  app_id: string
  name: string
  description: string | null
  is_builtin: boolean
  created_at: string
  updated_at: string
}

export interface PermissionGrant {
  id: string
  role_id: string
  resource_type: ResourceType | 'record'
  resource_id: string | null
  action: ActionType
  allowed: boolean
}

export interface FieldPermission {
  id: string
  role_id: string
  field_id: string
  is_hidden: boolean
  is_readonly: boolean
}

export interface RowFilterCondition {
  field: string
  op: 'eq' | 'neq' | 'gt' | 'lt' | 'gte' | 'lte' | 'in' | 'contains' | 'starts_with' | 'is_null' | 'is_not_null' | 'in_related'
  /** For `in_related`: a {@link RelatedRowFilter} on the table `field` links to. */
  value?: unknown
}

/** `in_related` value — keep the row when the row its `field` links to matches. */
export interface RelatedRowFilter {
  table_id: string
  conditions: RowFilterCondition[]
  logic?: 'AND' | 'OR'
}

export interface RowSecurityFilter {
  id: string
  role_id: string
  table_id: string
  filter_expr: {
    conditions: RowFilterCondition[]
    logic: 'AND' | 'OR'
  }
}

// All resource types shown in the Resources section
export const RESOURCE_TYPES: ResourceType[] = [
  'table', 'data_grid', 'form', 'report', 'dashboard', 'workflow', 'rule', 'kanban', 'chart', 'map', 'schedule', 'lookup', 'view', 'ai',
]

export const RESOURCE_LABELS: Record<ResourceType, string> = {
  table: 'Tables', data_grid: 'DataGrids', form: 'Forms', report: 'Reports', dashboard: 'Pages',
  workflow: 'Workflows', rule: 'Rules', kanban: 'Kanbans', chart: 'Charts', map: 'Maps', schedule: 'Schedules',
  lookup: 'Lookups', view: 'Views', ai: 'AI',
}

export const RESOURCE_ACTION_LABELS: Record<ResourceAction, string> = {
  view: 'View', create: 'Create', edit: 'Edit', delete: 'Delete', run: 'Run',
}

// Which resource actions apply per resource type
export const RESOURCE_ACTIONS: Record<ResourceType, ResourceAction[]> = {
  table:    ['view', 'create', 'edit', 'delete'],
  data_grid:['view', 'create', 'edit', 'delete'],
  form:     ['view', 'create', 'edit', 'delete', 'run'],
  report:   ['view', 'create', 'edit', 'delete', 'run'],
  dashboard:['view', 'create', 'edit', 'delete'],
  workflow: ['view', 'create', 'edit', 'delete', 'run'],
  // Rules are authored config — no 'run' action since they fire automatically
  // via bindings, not by direct invocation.
  rule:     ['view', 'create', 'edit', 'delete'],
  kanban:   ['view', 'create', 'edit', 'delete'],
  chart:    ['view', 'create', 'edit', 'delete'],
  map:      ['view', 'create', 'edit', 'delete'],
  schedule: ['view', 'create', 'edit', 'delete', 'run'],
  lookup:   ['view', 'create', 'edit', 'delete'],
  view:     ['view', 'create', 'edit', 'delete', 'run'],
  ai:       ['run', 'create'],
}

// Data section actions (for table records)
export const DATA_ACTIONS: DataAction[] = ['view', 'create', 'edit', 'delete']
export const DATA_ACTION_LABELS: Record<DataAction, string> = {
  view: 'View Records', create: 'Create Records', edit: 'Edit Records', delete: 'Delete Records',
}

// Built-in role grants (mirrors backend _BUILTIN_GRANTS).
//
// Contributor / Admin grants are derived from each resource's own action
// list (`RESOURCE_ACTIONS`) so we never grant a phantom 'run' on resources
// that don't have a run action (e.g. data_grid, rule). Contributor gets
// view + any non-mutating actions (run); Admin gets every action the
// resource exposes.
const _CONTRIBUTOR_ALLOWED: ResourceAction[] = ['view', 'run']

export const BUILTIN_GRANTS: Record<BuiltinRole, Array<{ resource_type: ResourceType | 'record'; action: ActionType }>> = {
  Viewer: [
    ...RESOURCE_TYPES.map((rt) => ({ resource_type: rt as ResourceType, action: 'view' as ActionType })),
    { resource_type: 'record', action: 'view' },
  ],
  Contributor: [
    ...RESOURCE_TYPES.flatMap((rt) =>
      RESOURCE_ACTIONS[rt]
        .filter((a) => _CONTRIBUTOR_ALLOWED.includes(a))
        .map((a) => ({ resource_type: rt as ResourceType, action: a as ActionType }))
    ),
    ...DATA_ACTIONS.map((a) => ({ resource_type: 'record' as const, action: a as ActionType })),
  ],
  Admin: [
    ...RESOURCE_TYPES.flatMap((rt) =>
      RESOURCE_ACTIONS[rt].map((a) => ({ resource_type: rt as ResourceType, action: a as ActionType }))
    ),
    ...DATA_ACTIONS.map((a) => ({ resource_type: 'record' as const, action: a as ActionType })),
  ],
}

// Legacy export for any remaining code that imports RESOURCE_ACTIONS from here
export const ACTIONS = ['view', 'create', 'edit', 'delete', 'run'] as const
