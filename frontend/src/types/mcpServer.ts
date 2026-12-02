export interface McpServer {
  id: string
  app_id: string
  name: string
  url: string
  description: string | null
  secret_name: string | null
  allowed_tools: string[] | null
  created_at: string
  updated_at: string
}
