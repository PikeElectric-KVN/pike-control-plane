import { apiClient } from './client'
import type {
  AppVersion, PublishRequest, SchemaDiff, CustomPageContent,
  FormTab, SuccessConfig, DataGridAttachment, VisibilityCondition, RecordPickerConfig,
} from '@/types'
import type { PaginatedResponse } from './client'

export interface SnapshotDashboard {
  id: string
  name: string
  layout: Record<string, unknown> | null
  page_kind?: 'standard' | 'custom'
  custom_content?: CustomPageContent | null
}

export interface SnapshotSection {
  id: string
  name: string
  content?: CustomPageContent | null
}

// Field types mirror the live `FormField` (@/types) so the form renderer can
// treat snapshot and live fields interchangeably. `bound_rule_ids` is the only
// snapshot-only addition; `form_id`/`created_at`/`updated_at` are omitted
// because the renderer never reads them.
export interface SnapshotFormField {
  id: string
  field_id: string
  display_order: number
  is_required: boolean
  is_readonly: boolean
  label: string | null
  col_span: number
  field_type_override: string | null
  visibility_condition: VisibilityCondition | null
  step_number: number
  validation_rules: Record<string, unknown>[] | null
  lookup_id: string | null
  lookup_field_map: Array<{ source: string; target: string; hidden?: boolean }> | null
  relation_display_field: string | null
  relation_field_map: Array<{ source: string; target: string; hidden?: boolean }> | null
  relation_table_id: string | null
  bound_rule_ids: string[]
}

export interface SnapshotForm {
  id: string
  name: string
  table_id: string
  description: string | null
  is_public: boolean
  steps_config: FormTab[] | null
  success_config: SuccessConfig | null
  data_grid_attachments: DataGridAttachment[] | null
  /** Related-grid placement and the record picker — see `Form.layout_config`. */
  layout_config?: { related?: 'below' | 'tabs'; picker?: RecordPickerConfig | null } | null
  fields: SnapshotFormField[]
}

export interface SnapshotReport {
  id: string
  name: string
  table_id: string | null
  report_type: string
  config: Record<string, unknown>
  // Optional — the publish serializer doesn't emit these, but the schedule and
  // chart widgets read them with fallbacks (`published_config ?? config`,
  // `!!view_id`), so declaring them keeps the shared type honest.
  view_id?: string | null
  published_config?: Record<string, unknown> | null
}

export interface PublishedSnapshot {
  version_number: number
  published_at: string | null
  snapshot: {
    dashboards: SnapshotDashboard[]
    sections?: SnapshotSection[]
    forms?: SnapshotForm[]
    reports?: SnapshotReport[]
  }
}

export const publishingApi = {
  publish: (_orgId: string, appId: string, data: PublishRequest) =>
    apiClient.post<AppVersion>(`/apps/${appId}/publish`, data).then((r) => r.data),

  versions: (_orgId: string, appId: string) =>
    apiClient
      .get<PaginatedResponse<AppVersion>>(`/apps/${appId}/versions`)
      .then((r) => r.data.items),

  revert: (_orgId: string, appId: string, versionNumber: number) =>
    apiClient
      .post<AppVersion>(`/apps/${appId}/versions/${versionNumber}/revert`)
      .then((r) => r.data),

  diff: (_orgId: string, appId: string) =>
    apiClient
      .get<SchemaDiff>(`/apps/${appId}/diff`)
      .then((r) => r.data),

  getPublishedSnapshot: (_orgId: string, appId: string) =>
    apiClient
      .get<PublishedSnapshot>(`/apps/${appId}/published/snapshot`)
      .then((r) => r.data),
}
