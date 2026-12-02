import { apiClient } from './client'
import type { DocumentTemplate } from '@/types/documentTemplate'

// The app's template bank (the 'templates' knowledge base, auto-created on
// first upload). List needs knowledge_base:view; upload needs record:create.
export const documentTemplatesApi = {
  list: (appId: string): Promise<DocumentTemplate[]> =>
    apiClient.get(`/apps/${appId}/document-templates`).then((r) => r.data),

  upload: (appId: string, file: File): Promise<DocumentTemplate> => {
    const fd = new FormData()
    fd.append('file', file)
    return apiClient
      .post(`/apps/${appId}/document-templates`, fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      .then((r) => r.data)
  },
}
