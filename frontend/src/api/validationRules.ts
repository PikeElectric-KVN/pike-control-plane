import { apiClient } from './client'

export type TriggerType = 'create' | 'update' | 'delete' | 'all'
export type RuleType =
  | 'required'
  | 'min_value'
  | 'max_value'
  | 'min_length'
  | 'max_length'
  | 'regex'
  | 'unique'
  | 'cross_field'
  | 'custom_sql'

export interface ValidationRule {
  id: string
  table_id: string
  name: string
  field_name: string | null
  trigger: TriggerType
  rule_type: RuleType
  rule_config: Record<string, unknown> | null
  error_message: string
  is_active: boolean
}

export interface ValidationRuleCreate {
  name: string
  field_name?: string | null
  trigger?: TriggerType
  rule_type: RuleType
  rule_config?: Record<string, unknown> | null
  error_message: string
  is_active?: boolean
}

export const validationRulesApi = {
  list: (tableId: string) =>
    apiClient.get<ValidationRule[]>(`/tables/${tableId}/validation-rules`).then((r) => r.data),

  create: (tableId: string, data: ValidationRuleCreate) =>
    apiClient
      .post<ValidationRule>(`/tables/${tableId}/validation-rules`, data)
      .then((r) => r.data),

  update: (tableId: string, ruleId: string, data: Partial<ValidationRuleCreate>) =>
    apiClient
      .put<ValidationRule>(`/tables/${tableId}/validation-rules/${ruleId}`, data)
      .then((r) => r.data),

  delete: (tableId: string, ruleId: string) =>
    apiClient.delete(`/tables/${tableId}/validation-rules/${ruleId}`),
}
