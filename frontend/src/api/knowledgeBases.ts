import { apiClient } from './client'
import type { AttachmentUrl } from './files'
import type { KnowledgeBase, KbDocument, KbSearchResult } from '@/types/knowledgeBase'

export const knowledgeBasesApi = {
  list: (appId: string): Promise<KnowledgeBase[]> =>
    apiClient.get(`/apps/${appId}/knowledge-bases`).then((r) => r.data),

  get: (appId: string, kbId: string): Promise<KnowledgeBase> =>
    apiClient.get(`/apps/${appId}/knowledge-bases/${kbId}`).then((r) => r.data),

  create: (appId: string, data: { name: string; description?: string }): Promise<KnowledgeBase> =>
    apiClient.post(`/apps/${appId}/knowledge-bases`, data).then((r) => r.data),

  remove: (appId: string, kbId: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/knowledge-bases/${kbId}`).then(() => {}),

  listDocuments: (appId: string, kbId: string): Promise<KbDocument[]> =>
    apiClient.get(`/apps/${appId}/knowledge-bases/${kbId}/documents`).then((r) => r.data),

  addText: (appId: string, kbId: string, data: { title: string; body: string }): Promise<KbDocument> =>
    apiClient.post(`/apps/${appId}/knowledge-bases/${kbId}/documents/text`, data).then((r) => r.data),

  addFile: (appId: string, kbId: string, file: File): Promise<KbDocument> => {
    const fd = new FormData()
    fd.append('file', file)
    return apiClient
      .post(`/apps/${appId}/knowledge-bases/${kbId}/documents/file`, fd, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
      .then((r) => r.data)
  },

  deleteDocument: (appId: string, kbId: string, docId: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/knowledge-bases/${kbId}/documents/${docId}`).then(() => {}),

  reindex: (appId: string, kbId: string, docId: string): Promise<KbDocument> =>
    apiClient.post(`/apps/${appId}/knowledge-bases/${kbId}/documents/${docId}/reindex`).then((r) => r.data),

  /** Embed every document that isn't searchable yet (pending / failed) — e.g.
   *  after an import or a promotion — with this app's embeddings settings. */
  reindexPending: (appId: string, kbId: string): Promise<{ reindexed: number; failed: number; errors: string[] }> =>
    apiClient.post(`/apps/${appId}/knowledge-bases/${kbId}/reindex-pending`).then((r) => r.data),

  search: (appId: string, kbId: string, query: string, topK = 5): Promise<KbSearchResult[]> =>
    apiClient
      .post(`/apps/${appId}/knowledge-bases/${kbId}/search`, { query, top_k: topK })
      .then((r) => r.data),

  // Authenticated blob → objectURL download (a bare <a href> would not carry
  // the bearer token).
  exportChunks: (appId: string, kbId: string, docId: string): Promise<void> =>
    apiClient
      .get(`/apps/${appId}/knowledge-bases/${kbId}/documents/${docId}/chunks/export`, {
        responseType: 'blob',
      })
      .then((r) => {
        const url = URL.createObjectURL(new Blob([r.data], { type: 'application/json' }))
        const a = document.createElement('a')
        a.href = url
        a.download = `kb-doc-${docId.slice(0, 8)}-chunks.json`
        a.click()
        URL.revokeObjectURL(url)
      }),

  // KB-scoped resolve (the generic /files/{id}/url route applies record-level
  // security, which KB viewing deliberately does not).
  getFileUrl: (appId: string, kbId: string, docId: string): Promise<AttachmentUrl> =>
    apiClient
      .get<AttachmentUrl>(`/apps/${appId}/knowledge-bases/${kbId}/documents/${docId}/file/url`)
      .then((r) => r.data),

  // Raw bytes via the authenticated KB-scoped endpoint. Same-origin, so it
  // also serves fetch-based previews (docx) that a cross-origin SAS URL
  // breaks — fetch() needs CORS where <img>/<iframe> don't.
  getFileBlob: (appId: string, kbId: string, docId: string): Promise<Blob> =>
    apiClient
      .get(`/apps/${appId}/knowledge-bases/${kbId}/documents/${docId}/file`, {
        responseType: 'blob',
      })
      .then((r) => r.data as Blob),

  downloadFile: (appId: string, kbId: string, docId: string, filename: string): Promise<void> =>
    knowledgeBasesApi.getFileBlob(appId, kbId, docId).then((blob) => {
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = filename
      a.click()
      URL.revokeObjectURL(url)
    }),
}
