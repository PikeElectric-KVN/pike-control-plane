import { apiClient } from './client'
import type { Field, FieldType } from '@/types'
import type { PaginatedResponse } from './client'

export const fieldsApi = {
  list: (_orgId: string, tableId: string) =>
    apiClient
      .get<PaginatedResponse<Field>>(`/tables/${tableId}/fields`)
      .then((r) => r.data.items),

  create: (
    _orgId: string,
    tableId: string,
    data: {
      name: string
      field_type: FieldType
      is_required?: boolean
      is_unique?: boolean
      is_indexed?: boolean
      is_readonly?: boolean
      display_order?: number
      formula?: string
      related_table_id?: string
      linked_form_id?: string
      sequence_config?: { prefix?: string; start?: number; increment?: number }
    },
  ) =>
    apiClient.post<Field>(`/tables/${tableId}/fields`, data).then((r) => r.data),

  update: (
    _orgId: string,
    _tableId: string,
    fieldId: string,
    data: Partial<{
      name: string
      label: string | null
      field_type: FieldType
      is_required: boolean
      is_unique: boolean
      is_indexed: boolean
      is_readonly: boolean
      formula: string
      related_table_id: string | null
      linked_form_id: string | null
      options: Record<string, unknown>
      display_order: number
      default_value: string | null
      auto_populate: Array<{ source_column: string; target_field_name: string }> | null
      result_format: string | null
      sequence_config: { prefix?: string; start?: number; increment?: number } | null
    }>,
  ) =>
    apiClient.patch<Field>(`/fields/${fieldId}`, data).then((r) => r.data),

  delete: (_orgId: string, _tableId: string, fieldId: string) =>
    apiClient.delete(`/fields/${fieldId}`).then((r) => r.data),
}
