import { apiClient } from './client'
import type { TableSavedView, SavedViewConfig } from '@/types'

export const savedViewsApi = {
  list: (tableId: string) =>
    apiClient.get<TableSavedView[]>(`/tables/${tableId}/views`).then((r) => r.data),

  create: (tableId: string, data: { name: string; config: SavedViewConfig; is_default?: boolean }) =>
    apiClient.post<TableSavedView>(`/tables/${tableId}/views`, data).then((r) => r.data),

  update: (tableId: string, viewId: string, data: { name?: string; config?: SavedViewConfig; is_default?: boolean }) =>
    apiClient.patch<TableSavedView>(`/tables/${tableId}/views/${viewId}`, data).then((r) => r.data),

  delete: (tableId: string, viewId: string) =>
    apiClient.delete(`/tables/${tableId}/views/${viewId}`).then((r) => r.data),
}
