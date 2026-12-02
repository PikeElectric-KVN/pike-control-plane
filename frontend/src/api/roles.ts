import { apiClient } from './client'
import type { FieldPermission, PermissionGrant, Role, RowSecurityFilter } from '@/types'

export interface BatchGrantsRequest {
  grants: Array<{
    resource_type: string
    resource_id?: string | null
    action: string
    allowed: boolean
  }>
}

export interface BatchFieldPermissionsRequest {
  permissions: Array<{
    field_id: string
    is_hidden: boolean
    is_readonly: boolean
  }>
}

export interface BatchRowFiltersRequest {
  filters: Array<{
    table_id: string
    conditions: Array<{ field: string; op: string; value?: unknown }>
    logic: 'AND' | 'OR'
  }>
}

export const rolesApi = {
  // ── Roles ────────────────────────────────────────────────────────────────

  list: (_orgId: string, appId: string) =>
    apiClient.get<Role[]>(`/apps/${appId}/roles`).then((r) => r.data),

  get: (_orgId: string, _appId: string, roleId: string) =>
    apiClient.get<Role>(`/roles/${roleId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: { name: string; description?: string }) =>
    apiClient.post<Role>(`/apps/${appId}/roles`, data).then((r) => r.data),

  update: (_orgId: string, _appId: string, roleId: string, data: Partial<Pick<Role, 'name' | 'description'>>) =>
    apiClient.patch<Role>(`/roles/${roleId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, roleId: string) =>
    apiClient.delete(`/roles/${roleId}`),

  clone: (_orgId: string, _appId: string, roleId: string, data: { name: string; description?: string }) =>
    apiClient.post<Role>(`/roles/${roleId}/clone`, data).then((r) => r.data),

  // ── Permission Grants ────────────────────────────────────────────────────

  getGrants: (_orgId: string, _appId: string, roleId: string) =>
    apiClient.get<PermissionGrant[]>(`/roles/${roleId}/grants`).then((r) => r.data),

  batchSetGrants: (_orgId: string, _appId: string, roleId: string, data: BatchGrantsRequest) =>
    apiClient.put<PermissionGrant[]>(`/roles/${roleId}/grants`, data).then((r) => r.data),

  addGrant: (_orgId: string, _appId: string, roleId: string, data: Omit<PermissionGrant, 'id' | 'role_id'>) =>
    apiClient.post<PermissionGrant>(`/roles/${roleId}/grants`, data).then((r) => r.data),

  deleteGrant: (_orgId: string, _appId: string, grantId: string) =>
    apiClient.delete(`/grants/${grantId}`),

  // ── Field Permissions ────────────────────────────────────────────────────

  getFieldPermissions: (_orgId: string, _appId: string, roleId: string) =>
    apiClient.get<FieldPermission[]>(`/roles/${roleId}/field-permissions`).then((r) => r.data),

  batchSetFieldPermissions: (
    _orgId: string,
    _appId: string,
    roleId: string,
    data: BatchFieldPermissionsRequest,
  ) => apiClient.put<FieldPermission[]>(`/roles/${roleId}/field-permissions`, data).then((r) => r.data),

  // ── Row Security Filters ─────────────────────────────────────────────────

  getRowFilters: (_orgId: string, _appId: string, roleId: string) =>
    apiClient.get<RowSecurityFilter[]>(`/roles/${roleId}/row-filters`).then((r) => r.data),

  batchSetRowFilters: (
    _orgId: string,
    _appId: string,
    roleId: string,
    data: BatchRowFiltersRequest,
  ) => apiClient.put<RowSecurityFilter[]>(`/roles/${roleId}/row-filters`, data).then((r) => r.data),
}
