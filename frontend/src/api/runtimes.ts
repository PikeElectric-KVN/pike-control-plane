import { apiClient } from './client'

export interface Runtime {
  id: string
  org_id: string | null
  name: string
  key_prefix: string
  is_default: boolean
  status: 'online' | 'offline'
  last_heartbeat: string | null
  created_at: string
}

export interface RuntimeCreated extends Runtime {
  key: string  // shown once at creation / key rotation
}

export const runtimesApi = {
  list: (orgId: string) =>
    apiClient.get<Runtime[]>(`/orgs/${orgId}/runtimes`).then(r => r.data),

  create: (orgId: string, name: string) =>
    apiClient.post<RuntimeCreated>(`/orgs/${orgId}/runtimes`, { name }).then(r => r.data),

  update: (orgId: string, runtimeId: string, data: { name?: string; is_default?: boolean }) =>
    apiClient.patch<Runtime>(`/orgs/${orgId}/runtimes/${runtimeId}`, data).then(r => r.data),

  delete: (orgId: string, runtimeId: string) =>
    apiClient.delete(`/orgs/${orgId}/runtimes/${runtimeId}`),

  rotateKey: (orgId: string, runtimeId: string) =>
    apiClient.post<RuntimeCreated>(`/orgs/${orgId}/runtimes/${runtimeId}/rotate-key`).then(r => r.data),
}
