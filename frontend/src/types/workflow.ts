export type TriggerType = 'record_created' | 'record_updated' | 'record_deleted' | 'scheduled' | 'manual'

export type NodeType = 'trigger' | 'action' | 'if_else' | 'switch' | 'loop' | 'parallel' | 'end'

export type ActionType =
  | 'send_email'
  | 'send_notification'
  | 'webhook'
  | 'rest_api'
  | 'create_record'
  | 'update_record'
  | 'delete_record'
  | 'python'
  | 'approval'
  | 'agent'
  | 'tool'
  | 'generate_document'

export interface Branch {
  label: string
  condition?: {
    field: string
    op: 'eq' | 'ne' | 'gt' | 'lt' | 'gte' | 'lte' | 'contains' | 'not_contains' | 'is_empty' | 'not_empty'
    value?: string
  }
  next_step_id?: string | null
}

export interface LoopConfig {
  items_field: string
  item_var: string
  body_step_id?: string | null
}

export interface WorkflowNode {
  id: string
  workflow_id: string
  node_type: NodeType
  label?: string | null
  action_type?: ActionType | null
  action_config: Record<string, unknown>
  next_step_id?: string | null
  branches?: Branch[] | null
  loop_config?: LoopConfig | null
  position_x: number
  position_y: number
  created_at: string
  updated_at: string
}

export interface Workflow {
  id: string
  app_id: string
  table_id: string | null
  name: string
  description: string | null
  is_active: boolean
  trigger_type: TriggerType
  trigger_config: Record<string, unknown>
  cron_expression: string | null
  flow_graph: FlowGraph | null
  runtime_id: string | null
  created_at: string
  updated_at: string
}

export interface FlowGraph {
  nodes: FlowGraphNode[]
  edges: FlowGraphEdge[]
}

export interface FlowGraphNode {
  id: string
  type: string
  position: { x: number; y: number }
  data: FlowNodeData
}

export interface FlowGraphEdge {
  id: string
  source: string
  target: string
  sourceHandle?: string | null
  targetHandle?: string | null
}

export interface FlowNodeData {
  nodeType: NodeType
  label: string
  actionType?: ActionType | null
  actionConfig?: Record<string, unknown>
  branches?: Branch[]
  loopConfig?: LoopConfig
  // Index signature so FlowNodeData satisfies @xyflow/react's
  // `Node<Record<string, unknown>>` constraint after the v12 upgrade.
  // Stops "FlowNodeData is not comparable to Record<string, unknown>"
  // errors across the workflow builder.
  [key: string]: unknown
}

// Legacy alias kept for any code that still references WorkflowStep
export type WorkflowStep = WorkflowNode

export interface WorkflowTrigger {
  id: string
  workflow_id: string
  name: string | null
  trigger_type: TriggerType
  table_id: string | null
  trigger_config: Record<string, unknown>
  cron_expression: string | null
  is_active: boolean
  runtime_id: string | null
  concurrency_policy: 'allow' | 'skip' | 'replace'
  depends_on_workflow_id: string | null
  timeout_minutes: number | null
  initial_context: Record<string, unknown> | null
  created_at: string
  updated_at: string
}
