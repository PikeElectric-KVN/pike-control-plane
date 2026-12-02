import { apiClient } from './client'
import type { AppMembership, AppInvite } from '@/types'
import type { PaginatedResponse } from './client'

export interface AppPermissions {
  is_admin: boolean
  portal_only: boolean
  can: Record<string, Record<string, boolean>>
}

export const membersApi = {
  list: (_orgId: string, appId: string) =>
    apiClient.get<PaginatedResponse<AppMembership>>(`/apps/${appId}/members`).then((r) => r.data.items),

  myMembership: (appId: string) =>
    apiClient.get<AppMembership>(`/apps/${appId}/my-membership`).then((r) => r.data),

  myPermissions: (appId: string, tableId?: string) =>
    apiClient
      .get<AppPermissions>(`/apps/${appId}/my-permissions`, {
        params: tableId ? { table_id: tableId } : undefined,
      })
      .then((r) => r.data),

  addMember: (_orgId: string, appId: string, data: { user_id: string; role_id: string; portal_only?: boolean }) =>
    apiClient.post<AppMembership>(`/apps/${appId}/members`, data).then((r) => r.data),

  update: (_orgId: string, appId: string, userId: string, data: { role_id?: string; portal_only?: boolean }) =>
    apiClient.patch<AppMembership>(`/apps/${appId}/members/${userId}`, data).then((r) => r.data),

  remove: (_orgId: string, appId: string, userId: string) =>
    apiClient.delete(`/apps/${appId}/members/${userId}`).then((r) => r.data),
}

export const invitesApi = {
  list: (_orgId: string, appId: string) =>
    apiClient.get<PaginatedResponse<AppInvite>>(`/apps/${appId}/invitations`).then((r) => r.data.items),

  create: (_orgId: string, appId: string, data: { email: string; role_id: string }) =>
    apiClient.post<AppInvite>(`/apps/${appId}/invitations`, { invitee_email: data.email, role_id: data.role_id }).then((r) => r.data),

  revoke: (_orgId: string, appId: string, inviteId: string) =>
    apiClient.delete(`/apps/${appId}/invitations/${inviteId}`).then((r) => r.data),

  getDetail: (token: string) =>
    apiClient.get<{ token: string; app_id: string; app_name: string; role_name: string; invitee_email: string; status: string; expires_at: string }>(`/invitations/${token}`).then((r) => r.data),

  accept: (token: string) =>
    apiClient.post(`/invitations/${token}/accept`).then((r) => r.data),
}
