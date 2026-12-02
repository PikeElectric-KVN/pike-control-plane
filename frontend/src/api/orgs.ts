import { apiClient } from './client'
import type { Org } from '@/types'

export interface OrgMember {
  id: string
  user_id: string
  email: string
  full_name: string
  role: 'owner' | 'admin' | 'member'
}

export interface OrgInvite {
  id: string
  org_id: string
  invitee_email: string
  role: string
  token: string
  status: string
  expires_at: string
  invited_by: string | null
  created_at: string
  updated_at: string
}

export interface OrgInviteDetail {
  token: string
  org_id: string
  org_name: string
  role: string
  invitee_email: string
  status: string
  expires_at: string
}

export const orgsApi = {
  list: () => apiClient.get<{ items: Org[] }>('/orgs').then((r) => r.data.items),

  get: (orgId: string) => apiClient.get<Org>(`/orgs/${orgId}`).then((r) => r.data),

  myRole: (orgId: string) =>
    apiClient.get<{ role: string; is_admin: boolean }>(`/orgs/${orgId}/my-role`).then((r) => r.data),

  listMembers: (orgId: string) =>
    apiClient.get<OrgMember[]>(`/orgs/${orgId}/members`).then((r) => r.data),

  updateMemberRole: (orgId: string, userId: string, role: string) =>
    apiClient.patch<OrgMember>(`/orgs/${orgId}/members/${userId}`, { role }).then((r) => r.data),

  removeMember: (orgId: string, userId: string) =>
    apiClient.delete(`/orgs/${orgId}/members/${userId}`),

  addMember: (orgId: string, userId: string, role: string) =>
    apiClient.post<OrgMember>(`/orgs/${orgId}/members`, { user_id: userId, role }).then((r) => r.data),

  deleteOrg: (orgId: string) =>
    apiClient.delete(`/orgs/${orgId}`),

  create: (data: { name: string; slug: string }) =>
    apiClient.post<Org>('/orgs', data).then((r) => r.data),

  update: (orgId: string, data: { name?: string; members_can_create_apps?: boolean; app_creation_role?: string }) =>
    apiClient.patch<Org>(`/orgs/${orgId}`, data).then((r) => r.data),

  metrics: (orgId: string) =>
    apiClient.get<OrgMetrics>(`/orgs/${orgId}/metrics`).then((r) => r.data),

  // Org-level invitations
  inviteByEmail: (orgId: string, data: { invitee_email: string; role: string }) =>
    apiClient.post<OrgInvite>(`/orgs/${orgId}/invitations`, data).then((r) => r.data),

  listOrgInvites: (orgId: string) =>
    apiClient.get<OrgInvite[]>(`/orgs/${orgId}/invitations`).then((r) => r.data),

  cancelOrgInvite: (orgId: string, inviteId: string) =>
    apiClient.delete(`/orgs/${orgId}/invitations/${inviteId}`),

  searchMembers: (orgId: string, q: string) =>
    apiClient.get<{ id: string; email: string; full_name: string }[]>(`/orgs/${orgId}/members/search`, { params: { q } }).then((r) => r.data),

  getOrgInviteDetail: (token: string) =>
    apiClient.get<OrgInviteDetail>(`/org-invitations/${token}`).then((r) => r.data),

  acceptOrgInvite: (token: string) =>
    apiClient.post<{ org_id: string; role: string }>(`/org-invitations/${token}/accept`).then((r) => r.data),
}

export interface OrgMetrics {
  total_apps: number
  apps_by_status: { status: string; count: number }[]
  total_tables: number
  total_forms: number
  total_reports: number
  total_dashboards: number
  total_workflows: number
  active_workflows: number
  inactive_workflows: number
  total_members: number
  audit_events_30d: number
  audit_by_category: { category: string; count: number }[]
  workflow_runs_by_status: { status: string; count: number }[]
  activity_by_day: { day: string; count: number }[]
  apps_trend: { day: string; count: number }[]
  recent_activity: {
    event_type: string
    event_category: string
    resource_type: string | null
    resource_id: string | null
    actor_id: string | null
    created_at: string
  }[]
}
