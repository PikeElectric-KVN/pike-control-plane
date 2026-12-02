export type EventCategory = 'data' | 'schema' | 'auth' | 'workflow' | 'admin'

export interface AuditEvent {
  id: string
  org_id: string
  app_id: string | null
  event_category: EventCategory
  event_type: string
  actor_id: string | null
  actor_name: string | null
  actor_email: string | null
  resource_type: string | null
  resource_id: string | null
  before: Record<string, unknown> | null
  after: Record<string, unknown> | null
  status: 'success' | 'failure'
  trace_id: string | null
  actor_ip: string | null
  created_at: string
}

export interface AuditFilters {
  event_category?: EventCategory
  event_type?: string
  actor_id?: string
  resource_type?: string
  status?: 'success' | 'failure'
  from_date?: string
  to_date?: string
}
