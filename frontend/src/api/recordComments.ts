import { apiClient } from './client'
import type { RecordComment } from '@/types'

export const commentsApi = {
  list: (tableId: string, recordId: string) =>
    apiClient
      .get<RecordComment[]>(`/tables/${tableId}/records/${recordId}/comments`)
      .then((r) => r.data),

  create: (tableId: string, recordId: string, content: string, parentId?: string | null) =>
    apiClient
      .post<RecordComment>(`/tables/${tableId}/records/${recordId}/comments`, {
        content,
        parent_id: parentId ?? null,
      })
      .then((r) => r.data),

  /** Author-only; the server stamps `edited_at` and re-parses mentions. */
  update: (commentId: string, content: string) =>
    apiClient.patch<RecordComment>(`/comments/${commentId}`, { content }).then((r) => r.data),

  delete: (commentId: string) =>
    apiClient.delete(`/comments/${commentId}`).then((r) => r.data),
}
