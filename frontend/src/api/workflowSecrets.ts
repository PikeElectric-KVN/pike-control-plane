import { apiClient } from './client'

export interface WorkflowSecret {
  id: string
  app_id: string
  name: string
  description: string | null
  created_at: string
  updated_at: string
}

export const workflowSecretsApi = {
  list: (appId: string): Promise<WorkflowSecret[]> =>
    apiClient.get(`/apps/${appId}/workflow-secrets`).then((r) => r.data),

  create: (appId: string, data: { name: string; description?: string; value: string }): Promise<WorkflowSecret> =>
    apiClient.post(`/apps/${appId}/workflow-secrets`, data).then((r) => r.data),

  update: (appId: string, secretId: string, data: { description?: string; value?: string }): Promise<WorkflowSecret> =>
    apiClient.put(`/apps/${appId}/workflow-secrets/${secretId}`, data).then((r) => r.data),

  delete: (appId: string, secretId: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/workflow-secrets/${secretId}`).then(() => {}),
}
