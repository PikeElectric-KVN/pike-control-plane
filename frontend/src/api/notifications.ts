import { apiClient } from './client'

export interface Notification {
  id: string
  user_id: string
  app_id: string | null
  title: string
  message: string
  is_read: boolean
  created_at: string
}

export const notificationsApi = {
  list: (limit = 50) =>
    apiClient.get<Notification[]>('/notifications', { params: { limit } }).then((r) => r.data),

  unreadCount: () =>
    apiClient.get<{ count: number }>('/notifications/unread-count').then((r) => r.data.count),

  markRead: (id: string) =>
    apiClient.post(`/notifications/${id}/read`).then((r) => r.data),

  markAllRead: () =>
    apiClient.post('/notifications/read-all').then((r) => r.data),

  delete: (id: string) =>
    apiClient.delete(`/notifications/${id}`).then((r) => r.data),
}

export const approvalsApi = {
  approve: (approvalId: string, note?: string) =>
    apiClient.post(`/workflow-approvals/${approvalId}/approve`, { note: note ?? null }).then((r) => r.data),

  reject: (approvalId: string, note?: string) =>
    apiClient.post(`/workflow-approvals/${approvalId}/reject`, { note: note ?? null }).then((r) => r.data),
}

/** Extract the approval ID embedded in a notification message, returns null if not an approval notification. */
export function extractApprovalId(message: string): string | null {
  const match = message.match(/__approval_id__:([a-f0-9-]{36})/)
  return match ? match[1] : null
}

/** Strip the __approval_id__ sentinel from the displayed message. */
export function cleanMessage(message: string): string {
  return message.replace(/\n\n__approval_id__:[a-f0-9-]{36}/, '').trim()
}
