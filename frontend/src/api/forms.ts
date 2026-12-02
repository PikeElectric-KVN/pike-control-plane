import { apiClient } from './client'
import type { Form, FormField } from '@/types'
import type { PaginatedResponse } from './client'

export const formsApi = {
  list: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<Form>>(`/apps/${appId}/forms`)
      .then((r) => r.data.items),

  get: (_orgId: string, _appId: string, formId: string) =>
    apiClient.get<Form>(`/forms/${formId}`).then((r) => r.data),

  create: (_orgId: string, appId: string, data: { name: string; table_id: string; description?: string }) =>
    apiClient.post<Form>(`/apps/${appId}/forms`, data).then((r) => r.data),

  update: (_orgId: string, _appId: string, formId: string, data: Partial<Form>) =>
    apiClient.patch<Form>(`/forms/${formId}`, data).then((r) => r.data),

  delete: (_orgId: string, _appId: string, formId: string) =>
    apiClient.delete(`/forms/${formId}`).then((r) => r.data),

  listFields: (_orgId: string, _appId: string, formId: string) =>
    apiClient.get<FormField[]>(`/forms/${formId}/fields`).then((r) => r.data),

  addField: (
    _orgId: string,
    _appId: string,
    formId: string,
    data: {
      field_id: string
      label?: string
      is_required?: boolean
      display_order?: number
      step_number?: number
      validation_rules?: Array<{ type: string; value: string; message: string }> | null
      visibility_condition?: { field_id: string; operator: string; value: string } | null
    },
  ) => apiClient.post<FormField>(`/forms/${formId}/fields`, data).then((r) => r.data),

  updateField: (
    _orgId: string,
    _appId: string,
    formFieldId: string,
    data: {
      label?: string
      is_required?: boolean
      is_readonly?: boolean
      display_order?: number
      col_span?: number
      field_type_override?: string | null
      step_number?: number
      validation_rules?: Array<{ type: string; value: string; message: string }> | null
      visibility_condition?: { field_id: string; operator: string; value: string } | null
      lookup_id?: string | null
      relation_display_field?: string | null
      lookup_field_map?: Array<{ source: string; target: string; hidden?: boolean }> | null
      relation_field_map?: Array<{ source: string; target: string; hidden?: boolean }> | null
      relation_table_id?: string | null
    },
  ) => apiClient.patch<FormField>(`/form-fields/${formFieldId}`, data).then((r) => r.data),

  removeField: (_orgId: string, _appId: string, formFieldId: string) =>
    apiClient.delete(`/form-fields/${formFieldId}`).then((r) => r.data),

  exportForm: (formId: string) =>
    apiClient.get<Record<string, unknown>>(`/forms/${formId}/export`).then((r) => r.data),

  importForm: (_orgId: string, appId: string, payload: Record<string, unknown>) =>
    apiClient.post<{ form_id: string; name: string }>(`/apps/${appId}/forms/import`, payload).then((r) => r.data),

  submit: (
    _orgId: string,
    _appId: string,
    formId: string,
    data: Record<string, unknown>,
    childRecords: Record<string, Record<string, string>[]> = {},
    recordId?: string,
    contextValues?: Record<string, string>,
    childDeletes: Record<string, string[]> = {},
  ) =>
    apiClient
      .post(`/forms/${formId}/submit`, {
        data,
        child_records: childRecords,
        child_deletes: childDeletes,
        record_id: recordId ?? null,
        context_values: contextValues ?? {},
      })
      .then((r) => r.data),
}
