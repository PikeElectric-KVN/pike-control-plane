export interface Tool {
  id: string
  // `app_id` is null for platform system tools (visible from every app).
  app_id: string | null
  is_system: boolean
  name: string
  description: string | null
  code: string
  input_schema: Record<string, unknown> | null
  created_at: string
  updated_at: string
}
