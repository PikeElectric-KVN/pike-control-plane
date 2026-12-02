import { apiClient } from './client'
import type { McpServer } from '@/types/mcpServer'

export interface McpServerInput {
  name: string
  url: string
  description?: string | null
  secret_name?: string | null
  allowed_tools?: string[] | null
}

export const mcpServersApi = {
  list: (appId: string): Promise<McpServer[]> =>
    apiClient.get(`/apps/${appId}/mcp-servers`).then((r) => r.data),

  create: (appId: string, data: McpServerInput): Promise<McpServer> =>
    apiClient.post(`/apps/${appId}/mcp-servers`, data).then((r) => r.data),

  update: (appId: string, id: string, data: Partial<McpServerInput>): Promise<McpServer> =>
    apiClient.patch(`/apps/${appId}/mcp-servers/${id}`, data).then((r) => r.data),

  remove: (appId: string, id: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/mcp-servers/${id}`).then(() => {}),

  // Agent attachment
  forAgent: (agentId: string): Promise<McpServer[]> =>
    apiClient.get(`/agents/${agentId}/mcp-servers`).then((r) => r.data),

  setForAgent: (agentId: string, ids: string[]): Promise<void> =>
    apiClient.put(`/agents/${agentId}/mcp-servers`, { mcp_server_ids: ids }).then(() => {}),
}
