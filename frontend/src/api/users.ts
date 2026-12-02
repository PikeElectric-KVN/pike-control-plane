import { apiClient } from './client'

export interface UserSearchResult {
  id: string
  email: string
  full_name: string
}

export interface SuperAdminEntry {
  id: string
  email: string
  full_name: string
  from_env: boolean
}

export interface AdminUser {
  id: string
  email: string
  full_name: string
  is_active: boolean
  created_at: string
}

export const usersApi = {
  search: (q: string) =>
    apiClient.get<UserSearchResult[]>('/users/search', { params: { q } }).then((r) => r.data),

  searchOrgMembers: (orgId: string, q: string) =>
    apiClient.get<UserSearchResult[]>(`/orgs/${orgId}/members/search`, { params: { q } }).then((r) => r.data),

  getOrgMember: (orgId: string, userId: string) =>
    apiClient.get<UserSearchResult>(`/orgs/${orgId}/members/${userId}/profile`).then((r) => r.data),

  listAll: () =>
    apiClient.get<AdminUser[]>('/admin/users').then((r) => r.data),

  deleteUser: (userId: string) =>
    apiClient.delete(`/admin/users/${userId}`),

  listSuperAdmins: () =>
    apiClient.get<SuperAdminEntry[]>('/admin/superadmins').then((r) => r.data),

  addSuperAdmin: (userId: string) =>
    apiClient.post<SuperAdminEntry>('/admin/superadmins', { user_id: userId }).then((r) => r.data),

  removeSuperAdmin: (userId: string) =>
    apiClient.delete(`/admin/superadmins/${userId}`),
}
