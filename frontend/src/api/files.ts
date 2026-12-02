import { apiClient } from './client'

export interface UploadedAttachment {
  id: string
  ref: string            // pikeblob:{id} — store this in the record cell
  filename: string
  content_type: string
  size: number
  is_svg: boolean
  url: string            // freshly-signed display URL
}

export interface AttachmentUrl {
  url: string
  filename: string
  content_type: string
  expires_in: number
}

export const filesApi = {
  upload: (
    appId: string,
    file: File | Blob,
    opts?: { filename?: string; isSvg?: boolean; onProgress?: (pct: number) => void },
  ): Promise<UploadedAttachment> => {
    const fd = new FormData()
    const name = opts?.filename ?? (file instanceof File ? file.name : 'file')
    fd.append('file', file, name)
    if (opts?.isSvg) fd.append('is_svg', 'true')
    return apiClient
      .post<UploadedAttachment>(`/apps/${appId}/files`, fd, {
        headers: { 'Content-Type': undefined as unknown as string }, // let axios set multipart boundary
        onUploadProgress: (e) => {
          if (opts?.onProgress && e.total) opts.onProgress(Math.round((e.loaded / e.total) * 100))
        },
      })
      .then((r) => r.data)
  },

  getUrl: (appId: string, attachmentId: string): Promise<AttachmentUrl> =>
    apiClient.get<AttachmentUrl>(`/apps/${appId}/files/${attachmentId}/url`).then((r) => r.data),

  /** Fetch the raw bytes of an attachment through the authenticated proxy
   *  (same-origin, so it works while online during prewarm). Used to cache the
   *  file for offline use. */
  getContent: (appId: string, attachmentId: string): Promise<Blob> =>
    apiClient
      .get(`/apps/${appId}/files/${attachmentId}/content`, { responseType: 'blob' })
      .then((r) => r.data as Blob),

  remove: (appId: string, attachmentId: string): Promise<void> =>
    apiClient.delete(`/apps/${appId}/files/${attachmentId}`).then(() => {}),
}
