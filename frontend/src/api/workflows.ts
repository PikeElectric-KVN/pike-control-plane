import { apiClient } from './client'
import type { Workflow, FlowGraph, FlowNodeData, WorkflowTrigger } from '@/types'
import type { PaginatedResponse } from './client'

export interface WorkflowRun {
  id: string
  workflow_id: string
  trigger_id: string | null
  trigger_name: string | null
  triggered_at: string
  trigger_type: string
  record_id: string | null
  status: 'running' | 'success' | 'failed' | 'partial' | 'pending_approval' | 'stopped' | 'skipped'
  steps_total: number
  steps_succeeded: number
  error: string | null
  duration_ms: number | null
}

export interface WorkflowApproval {
  id: string
  workflow_id: string
  run_id: string
  step_id: string
  app_id: string | null
  record_id: string | null
  approver_user_id: string | null
  status: 'pending' | 'approved' | 'rejected'
  decision_note: string | null
  decided_by: string | null
  created_at: string
  decided_at: string | null
}

export interface WorkflowStepRun {
  id: string
  run_id: string
  step_id: string
  step_order: number
  action_type: string
  status: 'success' | 'failed' | 'skipped'
  error: string | null
  duration_ms: number | null
  output: Record<string, unknown> | null
  logs: string | null
  started_at: string | null
  step_label: string | null
}

export interface GraphNodePayload {
  id: string
  node_type: string
  label?: string | null
  action_type?: string | null
  action_config?: Record<string, unknown>
  next_step_id?: string | null
  branches?: Array<{ label: string; condition?: Record<string, unknown>; next_step_id?: string | null }> | null
  loop_config?: Record<string, unknown> | null
  position_x: number
  position_y: number
}

export const workflowsApi = {
  list: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<Workflow>>(`/apps/${appId}/workflows`)
      .then((r) => r.data.items),

  get: (_orgId: string, _appId: string, workflowId: string) =>
    apiClient.get<Workflow>(`/workflows/${workflowId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: Partial<Workflow>) =>
    apiClient.post<Workflow>(`/apps/${appId}/workflows`, data).then((r) => r.data),

  update: (_orgId: string, _appId: string, workflowId: string, data: Partial<Workflow>) =>
    apiClient.patch<Workflow>(`/workflows/${workflowId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, workflowId: string) =>
    apiClient.delete(`/workflows/${workflowId}`).then((r) => r.data),

  /** Self-contained JSON payload for downloading and re-importing the
   *  workflow into another app. */
  exportWorkflow: (workflowId: string) =>
    apiClient.get(`/workflows/${workflowId}/export`).then((r) => r.data),

  /** Create a new workflow from an exported JSON document. The backend
   *  regenerates IDs and remaps every step-to-step reference. */
  importWorkflow: (_orgId: string, appId: string, payload: Record<string, unknown>) =>
    apiClient
      .post<{ workflow_id: string; name: string }>(`/apps/${appId}/workflows/import`, payload)
      .then((r) => r.data),

  toggle: (_orgId: string, _appId: string, workflowId: string) =>
    apiClient.post<Workflow>(`/workflows/${workflowId}/toggle`).then((r) => r.data),

  /** Save the full React Flow graph — replaces all existing steps. */
  saveGraph: (
    workflowId: string,
    nodes: GraphNodePayload[],
    flowGraph: FlowGraph,
  ) =>
    apiClient
      .put<Workflow>(`/workflows/${workflowId}/graph`, { nodes, flow_graph: flowGraph })
      .then((r) => r.data),

  listRuns: (_orgId: string, _appId: string, workflowId: string, limit = 50, triggerId?: string) =>
    apiClient
      .get<WorkflowRun[]>(`/workflows/${workflowId}/runs?limit=${limit}${triggerId ? `&trigger_id=${triggerId}` : ''}`)
      .then((r) => r.data),

  cancelRun: (runId: string) =>
    apiClient.post(`/workflow-runs/${runId}/cancel`).then((r) => r.data),

  /** Bulk-delete workflow runs (cascades to step rows + approvals).
   *  Scoped to a single app for permission/safety. */
  deleteRuns: (_orgId: string, appId: string, runIds: string[]) =>
    apiClient
      .post<{ deleted: number }>(`/apps/${appId}/workflow-runs/bulk-delete`, { run_ids: runIds })
      .then((r) => r.data),

  /** Execute a single node in isolation. For `action` nodes the handler runs
   *  for real (side effects DO happen). For flow-control nodes (if_else,
   *  switch, loop, parallel) the engine's branch-selection logic is
   *  evaluated and the result reports which path would be taken. */
  testStep: (
    workflowId: string,
    payload: {
      node_type?: 'action' | 'if_else' | 'switch' | 'loop' | 'parallel'
      action_type?: string
      action_config?: Record<string, unknown>
      branches?: unknown[]
      loop_config?: Record<string, unknown>
      record?: Record<string, unknown>
      context?: Record<string, unknown>
    },
  ) =>
    apiClient
      .post<{
        /** `pending`: the step was sent to a runtime that hadn't answered
         *  before the test stopped waiting — logs say which job to check. */
        status: 'success' | 'failed' | 'skipped' | 'pending'
        duration_ms: number
        output: Record<string, unknown>
        logs: string | null
        error: string | null
        pause_signal?: string | null
        skip_count?: number | null
      }>(`/workflows/${workflowId}/test-step`, payload)
      .then((r) => r.data),

  /** Captured input record + context from the most recent run of this step,
   *  for pre-filling the debug panel's JSON editors. */
  getStepLastInput: (stepId: string) =>
    apiClient
      .get<{ record: Record<string, unknown>; context: Record<string, unknown>; source_run_id: string | null }>(
        `/workflow-steps/${stepId}/last-run-input`,
      )
      .then((r) => r.data),

  cancelQueueItem: (itemId: string) =>
    apiClient.post(`/workflow-queue/${itemId}/cancel`).then((r) => r.data),

  listQueueItems: (workflowId: string) =>
    apiClient
      .get<Array<{ id: string; status: string; trigger_type: string; created_at: string | null; started_at: string | null; run_id: string | null }>>(
        `/workflows/${workflowId}/queue-items`,
      )
      .then((r) => r.data),

  run: (_orgId: string, _appId: string, workflowId: string, record: Record<string, unknown> = {}) =>
    apiClient
      .post<{
        status: string
        steps_total: number
        steps_succeeded: number
        error: string | null
        run_id: string | null
        outputs: Record<string, unknown>
      }>(`/workflows/${workflowId}/run`, { record })
      .then((r) => r.data),

  listAppRuns: (orgId: string, appId: string, limit = 100) =>
    apiClient
      .get<Array<WorkflowRun & { workflow_name: string }>>(`/apps/${appId}/workflow-runs?limit=${limit}`)
      .then((r) => r.data),

  getRunStepResults: (runId: string) =>
    apiClient
      .get<WorkflowStepRun[]>(`/workflow-runs/${runId}/step-results`)
      .then((r) => r.data),

  generatePythonCode: (
    appId: string,
    prompt: string,
    triggerType?: string,
    tableFields?: string[],
    existingCode?: string,
  ) =>
    apiClient
      .post<{ code: string }>(`/apps/${appId}/ai/generate-python-code`, {
        prompt,
        trigger_type: triggerType,
        table_fields: tableFields ?? [],
        existing_code: existingCode || null,
      })
      .then((r) => r.data.code),

  // Approvals
  listMyApprovals: (status = 'pending') =>
    apiClient
      .get<WorkflowApproval[]>(`/my-approvals?status=${status}`)
      .then((r) => r.data),

  approve: (approvalId: string, note?: string) =>
    apiClient
      .post(`/workflow-approvals/${approvalId}/approve`, { note })
      .then((r) => r.data),

  reject: (approvalId: string, note?: string) =>
    apiClient
      .post(`/workflow-approvals/${approvalId}/reject`, { note })
      .then((r) => r.data),

  // Standalone triggers
  listAppTriggers: (appId: string) =>
    apiClient.get<WorkflowTrigger[]>(`/apps/${appId}/triggers`).then((r) => r.data),

  listTriggers: (workflowId: string) =>
    apiClient.get<WorkflowTrigger[]>(`/workflows/${workflowId}/triggers`).then((r) => r.data),

  createTrigger: (workflowId: string, data: Partial<WorkflowTrigger>) =>
    apiClient.post<WorkflowTrigger>(`/workflows/${workflowId}/triggers`, data).then((r) => r.data),

  updateTrigger: (workflowId: string, triggerId: string, data: Partial<WorkflowTrigger>) =>
    apiClient.patch<WorkflowTrigger>(`/workflows/${workflowId}/triggers/${triggerId}`, data).then((r) => r.data),

  deleteTrigger: (workflowId: string, triggerId: string) =>
    apiClient.delete(`/workflows/${workflowId}/triggers/${triggerId}`).then((r) => r.data),
}
