import { apiClient } from './client'

export interface AICheckpoint {
  id: string
  app_id: string
  user_id: string
  resource_type: string
  resource_id: string
  label: string
  content: { html: string; css: string; js: string }
  created_at: string
}

export const aiCheckpointsApi = {
  list: (appId: string, resourceId: string): Promise<AICheckpoint[]> =>
    apiClient
      .get<AICheckpoint[]>(`/apps/${appId}/checkpoints`, { params: { resource_id: resourceId } })
      .then((r) => r.data),

  create: (
    appId: string,
    data: { resource_type: string; resource_id: string; label: string; content: { html: string; css: string; js: string } },
  ): Promise<AICheckpoint> =>
    apiClient.post<AICheckpoint>(`/apps/${appId}/checkpoints`, data).then((r) => r.data),

  delete: (appId: string, checkpointId: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/checkpoints/${checkpointId}`).then(() => undefined),
}
