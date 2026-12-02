import { apiClient } from './client'
import type { TableRelationship } from '@/types'

export const designerApi = {
  getLayout: (_orgId: string, appId: string) =>
    apiClient.get(`/apps/${appId}/designer`).then((r) => r.data),

  saveLayout: (_orgId: string, appId: string, data: unknown) =>
    apiClient.put(`/apps/${appId}/designer`, data).then((r) => r.data),

  listRelationships: (_orgId: string, appId: string) =>
    apiClient
      .get<TableRelationship[]>(`/apps/${appId}/designer`)
      .then((r) => (r.data as { relationships?: TableRelationship[] }).relationships ?? []),

  createRelationship: (
    _orgId: string,
    appId: string,
    data: {
      from_table_id: string
      to_table_id: string
      from_field_id: string
      to_field_id: string
      relationship_type: string
      label?: string
    },
  ) =>
    apiClient
      .post<TableRelationship>(`/apps/${appId}/relationships`, data)
      .then((r) => r.data),

  // ── Org level — the DB Designer lives on the org, as its tables do ──────────

  getOrgLayout: (orgId: string) =>
    apiClient.get(`/orgs/${orgId}/designer`).then((r) => r.data),

  saveOrgLayout: (orgId: string, data: unknown) =>
    apiClient.put(`/orgs/${orgId}/designer`, data).then((r) => r.data),

  listOrgRelationships: (orgId: string) =>
    apiClient
      .get(`/orgs/${orgId}/designer`)
      .then((r) => (r.data as { relationships?: TableRelationship[] }).relationships ?? []),

  createOrgRelationship: (
    orgId: string,
    data: {
      from_table_id: string
      to_table_id: string
      from_field_id: string
      to_field_id: string
      relationship_type: string
      label?: string
    },
  ) =>
    apiClient
      .post<TableRelationship>(`/orgs/${orgId}/relationships`, data)
      .then((r) => r.data),

  updateRelationship: (_orgId: string, _appId: string, relId: string, data: Partial<TableRelationship>) =>
    apiClient
      .patch<TableRelationship>(`/relationships/${relId}`, data)
      .then((r) => r.data),

  deleteRelationship: (_orgId: string, _appId: string, relId: string) =>
    apiClient.delete(`/relationships/${relId}`).then((r) => r.data),
}
